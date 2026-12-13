"""Validation against published data: certified motors and measured static fires.

Two questions, two kinds of evidence:

**Does the stand measure a motor correctly?** Eight certified commercial motors
(Cesaroni, AeroTech, Animal Motor Works) are fired through the simulated stand
using their *published* thrust curves as the true thrust. Each one gets a load
cell sized for it (the smallest standard S-beam with 2x margin over the peak),
the HX711's 80 SPS, conversion noise and combustion roughness, the wire protocol,
the decoder and the NFPA 1125 reduction. The result is checked against the
certification label (class letter, average thrust and, where the maker prints
it, total impulse) and against the certified curve's own reduction.

**Does the ballistics model predict a real motor?** Two static fires of the same
four-grain BATES O-class motor by the MIT Rocket Team, published with openMotor's
test suite (measured average thrust, burn time, specific impulse and chamber
pressure; two nozzle throats). The propellant's burn-rate law and the grain and
nozzle geometry are taken as published. The one unknown, the c* (combustion)
efficiency, is fitted to the first firing's specific impulse, and the model then
*predicts* the second firing, whose smaller throat runs the chamber twice as hard.

Sources
-------
* Certified curves: RASP ``.eng`` files as distributed with RocketPy
  (``data/motors``, MIT licence, commit d703905), originally from the makers'
  certification data on thrustcurve.org. Copies in ``hotfire/data/certified``.
* Static fires: openMotor (github.com/reilleya/openMotor, commit ``dcc7fd6``,
  ``test/data/real/o3100`` and ``o3800``):
  motor definitions (``motor.ric``) and measured statistics (``test.yaml``);
  the peak chamber pressures are the maxima of the published pressure traces.
* Divergence factor λ = (1 + cos α)/2: Sutton & Biblarz, *Rocket Propulsion
  Elements*, 9th ed., eq. 3-34.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import cache
from importlib import resources

import numpy as np

from .analysis import BurnReport, analyze, impulse_class
from .ballistics import G0, BatesGrain, Motor, Nozzle, Propellant, simulate_burn
from .capture import TestRecord, from_wire
from .report import EngMotor, Prediction, parse_eng
from .simulate import HostScript, SensorConfig, SimulatedStand

# --------------------------------------------------------------- certified motors

#: Standard S-beam capacities, kg (the console's sizing calculator offers the same).
CAPACITIES_KG = (5, 10, 20, 50, 100, 200, 300, 500)
RATED_MV_PER_V = 2.0
HX711_GAIN = 128
MARGIN = 2.0  #: capacity / peak thrust


@dataclass(frozen=True, slots=True)
class CertifiedMotor:
    """A commercial motor and the numbers its maker prints on it."""

    file: str
    maker: str
    product: str  #: what the motor is sold as
    designation: str  #: certified class + average thrust, e.g. "K360"
    label_impulse: float | None  #: N·s, when the product name carries it (CTI, AMW)

    @property
    def label_class(self) -> str:
        return self.designation[0]

    @property
    def label_average(self) -> float:
        return float(self.designation[1:])


CERTIFIED: tuple[CertifiedMotor, ...] = (
    CertifiedMotor("Cesaroni_1281K360-13A.eng", "Cesaroni", "Pro54 1281K360 White", "K360", 1281),
    CertifiedMotor("Cesaroni_1597K400-14A.eng", "Cesaroni", "Pro54 1597K400 Green3", "K400", 1597),
    CertifiedMotor("Cesaroni_2285K260-P.eng", "Cesaroni", "Pro54 2285K260 Classic", "K260", 2285),
    CertifiedMotor("Cesaroni_1997K650-21A.eng", "Cesaroni", "Pro54 1997K650 Pink", "K650", 1997),
    CertifiedMotor("Cesaroni_3683L851-P.eng", "Cesaroni", "Pro75 3683L851 White", "L851", 3683),
    CertifiedMotor(
        "AMW_1791K710-P.eng", "Animal Motor Works", "54 mm 1791K710 Blue Baron", "K710", 1791
    ),
    CertifiedMotor("AeroTech_K400C.eng", "AeroTech", "K400C Classic DMS", "K400", None),
    CertifiedMotor("AeroTech_K1000T.eng", "AeroTech", "K1000T Blue Thunder", "K1000", None),
)


def load_certified(motor: CertifiedMotor) -> EngMotor:
    """The published thrust curve of ``motor``."""
    text = resources.files("hotfire").joinpath("data", "certified", motor.file).read_text()
    return parse_eng(text)


def cell_for(peak_n: float) -> tuple[int, SensorConfig]:
    """The smallest standard load cell with :data:`MARGIN` over ``peak_n``, as the stand sees it.

    HX711 counts per newton are ratiometric: 2^24 · gain · S / F_cap. The
    conversion noise is a fixed input voltage (90 nV rms at 80 SPS), so it
    stays the same number of counts whatever the cell.
    """
    for kg in CAPACITIES_KG:
        if kg * G0 >= MARGIN * peak_n:
            break
    else:
        raise ValueError(f"no standard cell up to {CAPACITIES_KG[-1]} kg covers {peak_n:.0f} N")
    counts_per_n = 2**24 * HX711_GAIN * RATED_MV_PER_V / 1000 / (kg * G0)
    return kg, SensorConfig(counts_per_newton=round(counts_per_n, 1))


@dataclass(slots=True)
class CertifiedCheck:
    """One certified motor fired through the simulated stand."""

    motor: CertifiedMotor
    curve: EngMotor
    reference: Prediction  #: NFPA reduction of the published curve itself
    record: TestRecord
    report: BurnReport  #: what Hotfire measured
    cell_kg: int

    @property
    def impulse_error(self) -> float:
        """Measured / certified-curve total impulse - 1."""
        return self.report.total_impulse / self.reference.total_impulse - 1.0

    @property
    def label_impulse_error(self) -> float | None:
        li = self.motor.label_impulse
        return None if li is None else self.report.total_impulse / li - 1.0

    @property
    def average_error(self) -> float:
        """Measured average thrust / the label's average thrust - 1."""
        return self.report.average_thrust / self.motor.label_average - 1.0

    @property
    def average_reference_error(self) -> float:
        """Measured / certified-curve average thrust - 1."""
        return self.report.average_thrust / self.reference.average_thrust - 1.0

    @property
    def burn_time_error(self) -> float:
        return self.report.burn_time / self.reference.burn_time - 1.0

    @property
    def class_matches(self) -> bool:
        return self.report.motor_class.letter == self.motor.label_class

    @property
    def on_class_edge(self) -> bool:
        """Certified impulse within 1 % of a class edge (1281 N·s: K starts at 1280)."""
        ref = self.motor.label_impulse or self.reference.total_impulse
        mc = impulse_class(ref)
        return min(ref / mc.lower - 1.0, 1.0 - ref / mc.upper) <= 0.01

    @property
    def passed(self) -> bool:
        """Within the tolerances stated in docs/validation.md.

        Against the certified curve: impulse within 1 %, average thrust within 1 %,
        burn time within 2 %. Against the label: impulse within 1.5 %, average
        thrust within 4 % (labels are rounded, and makers time the burn by their
        own rule), class letter equal unless the certified impulse sits within
        1 % of a class edge, where a 0.1 % measurement error may flip it.
        """
        label = self.label_impulse_error
        return (
            (self.class_matches or self.on_class_edge)
            and abs(self.impulse_error) <= 0.01
            and abs(self.average_reference_error) <= 0.01
            and abs(self.burn_time_error) <= 0.02
            and (label is None or abs(label) <= 0.015)
            and abs(self.average_error) <= 0.04
        )


def check_certified(motor: CertifiedMotor, seed: int = 11) -> CertifiedCheck:
    """Fire ``motor``'s published curve through the stand and reduce what it records."""
    eng = load_certified(motor)
    t = np.array([0.0, *eng.t])
    f = np.array([0.0, *eng.thrust])
    reference = Prediction.from_curve(t, f)
    kg, sensors = cell_for(float(f.max()))
    stand = SimulatedStand(
        sensors=sensors,
        curve=(t, f),
        seed=seed,
        script=HostScript(post_burn_s=2.0),
    )
    wire, _ = stand.run()
    record = from_wire(wire)
    report = analyze(record, propellant_mass=eng.propellant_kg or None)
    return CertifiedCheck(motor, eng, reference, record, report, kg)


@cache
def certified_checks() -> tuple[CertifiedCheck, ...]:
    """Every motor in :data:`CERTIFIED`, cached (each is a full simulated test)."""
    return tuple(check_certified(m) for m in CERTIFIED)


# ------------------------------------------------------------ measured static fires

#: MIT Rocket Team "Ocean Water" APCP as published in openMotor's motor files:
#: r = a P^n with a = 1.467e-5 m/s/Pa^n (= 2.874 mm/s/MPa^n), n = 0.382,
#: T0 = 3500 K, M = 23.67 kg/kmol, k = 1.25, cast density 1650 kg/m^3.
OCEAN_WATER_A_SI = 1.467e-5
OCEAN_WATER_N = 0.382


def ocean_water(c_star_efficiency: float = 1.0) -> Propellant:
    a_mm = OCEAN_WATER_A_SI * 1e3 * (1e6**OCEAN_WATER_N)
    return Propellant(
        name="Ocean Water (MIT Rocket Team APCP)",
        density=1650.0,
        k=1.25,
        molar_mass=23.67,
        t0=3500.0,
        c_star_efficiency=c_star_efficiency,
        burn_rate=((0.0, 6.895, a_mm, OCEAN_WATER_N),),
    )


@dataclass(frozen=True, slots=True)
class FireStats:
    """Headline numbers of one firing, measured or predicted."""

    average_thrust: float  #: N
    burn_time: float  #: s
    isp: float  #: s
    peak_pressure: float | None = None  #: MPa absolute


@dataclass(frozen=True, slots=True)
class StaticFire:
    """A published static fire of a BATES motor."""

    key: str
    title: str
    throat_d: float  #: m
    measured: FireStats
    openmotor: FireStats  #: openMotor 0.4.0's prediction, from its regression data
    propellant_mass: float = 15.51  #: kg, as weighed

    def motor(self, c_star_efficiency: float) -> Motor:
        """The firing's motor: 4 BATES grains (127.4 x 43.7 x 209.6 mm), 15° conical nozzle."""
        return Motor(
            name=f"MIT 4-grain 127 mm BATES, {self.throat_d * 1e3:.2f} mm throat",
            propellant=ocean_water(c_star_efficiency),
            grain=BatesGrain(segments=4, outer_d=0.127356, core_d=0.0436881, length=0.2095504),
            nozzle=Nozzle(
                throat_d=self.throat_d, exit_d=0.1016002, efficiency=0.90, divergence_deg=15.0
            ),
            chamber_d=0.128,
            chamber_length=0.860,
            case_od=0.152,
            case_length=1.10,
            hardware_mass=0.0,
        )


STATIC_FIRES: tuple[StaticFire, ...] = (
    StaticFire(
        "o3100",
        "Test 1, 34.47 mm throat",
        0.0344679,
        measured=FireStats(3100.0, 9.8, 206.0, 2.790),
        openmotor=FireStats(3227.0, 9.66, 205.149),
    ),
    StaticFire(
        "o3800",
        "Test 2, 29.21 mm throat",
        0.0292101,
        measured=FireStats(3800.0, 7.25, 209.0, 5.728),
        openmotor=FireStats(4203.0, 7.89, 218.392),
    ),
)
CALIBRATION_FIRE = 0  #: index of the firing the c* efficiency is fitted to


@dataclass(slots=True)
class FirePrediction:
    fire: StaticFire
    model: FireStats
    t: np.ndarray
    thrust: np.ndarray
    pressure: np.ndarray  #: MPa
    calibration: bool  #: True for the firing the efficiency was fitted to

    def error(self, field: str) -> float:
        """Model / measured - 1 for a :class:`FireStats` field, e.g. ``"isp"``."""
        measured = getattr(self.fire.measured, field)
        return float(getattr(self.model, field)) / float(measured) - 1.0


def predict_fire(fire: StaticFire, c_star_efficiency: float, dt: float = 5e-4) -> FirePrediction:
    """Run the ballistics model for ``fire`` and reduce it like a measurement."""
    motor = fire.motor(c_star_efficiency)
    burn = simulate_burn(motor, dt=dt)
    pred = Prediction.from_curve(burn.t, burn.thrust)
    isp = burn.total_impulse / (motor.propellant_mass * G0)
    stats = FireStats(pred.average_thrust, pred.burn_time, isp, burn.peak_pressure / 1e6)
    return FirePrediction(fire, stats, burn.t, burn.thrust, burn.pressure / 1e6, False)


def fit_c_star_efficiency(fire: StaticFire, iterations: int = 4) -> float:
    """c* efficiency that makes the model's Isp equal the measured Isp of ``fire``.

    Delivered Isp is close to proportional to c* (thrust = C_F P_c A_t and
    mass flow = P_c A_t / c*), so a fixed-point update converges in a few steps.
    """
    eta = 1.0
    for _ in range(iterations):
        isp = predict_fire(fire, eta, dt=1e-3).model.isp
        eta *= fire.measured.isp / isp
    return eta


@dataclass(slots=True)
class StaticFireValidation:
    c_star_efficiency: float
    nominal: list[FirePrediction]  #: c* efficiency 1, as published
    fitted: list[FirePrediction]  #: efficiency fitted on the calibration firing


@cache
def static_fire_validation() -> StaticFireValidation:
    """Both firings, as published and with the fitted c* efficiency (cached)."""
    eta = fit_c_star_efficiency(STATIC_FIRES[CALIBRATION_FIRE])
    nominal = [predict_fire(f, 1.0) for f in STATIC_FIRES]
    fitted = []
    for i, f in enumerate(STATIC_FIRES):
        p = predict_fire(f, eta)
        p.calibration = i == CALIBRATION_FIRE
        fitted.append(p)
    return StaticFireValidation(eta, nominal, fitted)


def worst(values: list[float]) -> float:
    """Largest magnitude in ``values`` with its sign, NaN for an empty list."""
    return max(values, key=abs) if values else math.nan

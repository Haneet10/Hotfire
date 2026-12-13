"""Lumped-parameter internal ballistics for a solid motor with BATES grains.

This is what makes the simulated test stand believable: the thrust curve is
not a canned shape but the result of integrating the chamber mass balance

.. math::

    \\frac{d(P_c V)}{dt} = R T_0 \\left(\\rho_p A_b r - \\frac{P_c A_t}{c^*}\\right),
    \\qquad \\frac{dV}{dt} = A_b r, \\qquad \\frac{dx}{dt} = r(P_c)

with Saint-Robert's burn-rate law :math:`r = a P_c^n`, BATES grain geometry
for the burning area :math:`A_b(x)`, choked nozzle flow, and the ideal
thrust coefficient :math:`F = \\eta_n C_F P_c A_t`. It reproduces the
ignition rise, the progressive/regressive plateau of a BATES motor and the
exponential tail-off after burnout.

References
----------
* G. P. Sutton & O. Biblarz, *Rocket Propulsion Elements*, 9th ed.,
  ch. 3 (C_F, area-Mach relation) and ch. 12-13 (mass balance, BATES grains).
* R. Nakka, *KNSB propellant* and *Burn rate of KN-sorbitol*,
  nakka-rocketry.net: density, k, molar mass, T0 and the piecewise a/n table
  (also the values used by openMotor's KNSB preset).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

import numpy as np

G0 = 9.80665  #: standard gravity, m/s^2
R_UNIVERSAL = 8314.462618  #: J/(kmol K)
P_ATM = 101_325.0  #: Pa


@dataclass(frozen=True, slots=True)
class Propellant:
    """Propellant thermochemistry and piecewise Saint-Robert burn rate.

    ``burn_rate`` rows are ``(p_min_MPa, p_max_MPa, a, n)`` with
    :math:`r\\,[\\mathrm{mm/s}] = a\\,(P\\,[\\mathrm{MPa}])^n`.
    """

    name: str
    density: float  #: kg/m^3 (as cast)
    k: float  #: ratio of specific heats of the exhaust mixture
    molar_mass: float  #: kg/kmol
    t0: float  #: adiabatic chamber temperature, K
    c_star_efficiency: float
    burn_rate: tuple[tuple[float, float, float, float], ...]

    @property
    def gamma_fn(self) -> float:
        """Vandenkerckhove function Γ(k) = √k (2/(k+1))^((k+1)/(2(k-1)))."""
        k = self.k
        return float(math.sqrt(k) * (2.0 / (k + 1.0)) ** ((k + 1.0) / (2.0 * (k - 1.0))))

    @property
    def c_star_ideal(self) -> float:
        """Ideal characteristic velocity c* = √(R T0 / M) / Γ, m/s."""
        return math.sqrt(R_UNIVERSAL * self.t0 / self.molar_mass) / self.gamma_fn

    @property
    def c_star(self) -> float:
        """Delivered characteristic velocity, m/s."""
        return self.c_star_ideal * self.c_star_efficiency

    def rate(self, pc: float) -> float:
        """Burn rate in m/s at absolute chamber pressure ``pc`` (Pa)."""
        p = max(pc, 1.0) / 1e6
        rows = self.burn_rate
        row = rows[0] if p < rows[0][0] else rows[-1]
        for lo, hi, a, n in rows:
            if lo <= p < hi:
                row = (lo, hi, a, n)
                break
        _, _, a, n = row
        return float(a * p**n * 1e-3)


KNSB = Propellant(
    name="KNSB (65/35 KNO3 / sorbitol)",
    density=1841.0 * 0.95,  # ideal 1.841 g/cm^3 at a typical 95 % cast density
    k=1.137,
    molar_mass=39.9,
    t0=1600.0,
    c_star_efficiency=0.95,
    burn_rate=(
        (0.101, 0.807, 10.708, 0.625),
        (0.807, 1.503, 8.763, -0.314),
        (1.503, 3.792, 7.852, -0.013),
        (3.792, 7.033, 3.907, 0.535),
        (7.033, 10.67, 9.653, 0.064),
    ),
)


@dataclass(frozen=True, slots=True)
class BatesGrain:
    """N cylindrical segments, outer surface inhibited, core and both ends burn."""

    segments: int
    outer_d: float  #: m
    core_d: float  #: m
    length: float  #: m, per segment

    @property
    def web(self) -> float:
        """Web thickness (distance to burnout), m."""
        return min((self.outer_d - self.core_d) / 2.0, self.length / 2.0)

    def burn_area(self, x: float) -> float:
        """Burning surface area after regressing ``x`` metres, m^2."""
        d = self.core_d + 2.0 * x
        length = self.length - 2.0 * x
        if d >= self.outer_d or length <= 0.0:
            return 0.0
        core = math.pi * d * length
        ends = 2.0 * math.pi / 4.0 * (self.outer_d**2 - d**2)
        return self.segments * (core + ends)

    def volume(self, x: float = 0.0) -> float:
        """Remaining propellant volume after regressing ``x``, m^3."""
        d = self.core_d + 2.0 * x
        length = self.length - 2.0 * x
        if d >= self.outer_d or length <= 0.0:
            return 0.0
        return self.segments * math.pi / 4.0 * (self.outer_d**2 - d**2) * length


@dataclass(frozen=True, slots=True)
class Nozzle:
    """Conical nozzle described by throat and exit diameters."""

    throat_d: float  #: m
    exit_d: float  #: m
    efficiency: float = 0.85  #: two-phase flow, friction and other losses
    #: Conical divergence half-angle, degrees. 0 leaves divergence to ``efficiency``
    #: (the demo motor lumps it in); otherwise thrust is also scaled by
    #: λ = (1 + cos α) / 2 (Sutton eq. 3-34).
    divergence_deg: float = 0.0

    @property
    def divergence_factor(self) -> float:
        """Momentum lost to a conical exit, λ = (1 + cos α) / 2."""
        return (1.0 + math.cos(math.radians(self.divergence_deg))) / 2.0

    @property
    def throat_area(self) -> float:
        return math.pi / 4.0 * self.throat_d**2

    @property
    def expansion_ratio(self) -> float:
        return (self.exit_d / self.throat_d) ** 2


@dataclass(frozen=True, slots=True)
class Motor:
    """A complete motor: propellant, grain, nozzle and chamber."""

    name: str
    propellant: Propellant
    grain: BatesGrain
    nozzle: Nozzle
    chamber_d: float  #: m, inner diameter of the casing / liner
    chamber_length: float  #: m
    case_od: float = 0.038  #: m, outside diameter of the motor case (for .eng export)
    case_length: float = 0.180  #: m, overall motor length, closures and nozzle included
    hardware_mass: float = 0.290  #: kg, case, closures and nozzle (no propellant)

    @property
    def propellant_mass(self) -> float:
        """Initial propellant mass, kg."""
        return self.grain.volume() * self.propellant.density

    @property
    def kn_initial(self) -> float:
        """Initial Klemmung, burning area over throat area."""
        return self.grain.burn_area(0.0) / self.nozzle.throat_area

    def with_throat(self, throat_d: float) -> Motor:
        """Copy with a different throat diameter (exit kept at the same ratio)."""
        ratio = self.nozzle.exit_d / self.nozzle.throat_d
        return replace(
            self, nozzle=replace(self.nozzle, throat_d=throat_d, exit_d=throat_d * ratio)
        )


def area_mach_ratio(mach: float, k: float) -> float:
    """Isentropic A/A* for Mach number ``mach`` (Sutton eq. 3-14)."""
    term = (2.0 / (k + 1.0)) * (1.0 + (k - 1.0) / 2.0 * mach**2)
    return float(term ** ((k + 1.0) / (2.0 * (k - 1.0))) / mach)


def exit_mach(expansion_ratio: float, k: float) -> float:
    """Supersonic Mach number for a given area ratio, by bisection."""
    if expansion_ratio <= 1.0:
        return 1.0
    lo, hi = 1.0, 50.0
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if area_mach_ratio(mid, k) < expansion_ratio:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def thrust_coefficient(pc: float, pa: float, expansion_ratio: float, k: float) -> float:
    """Ideal thrust coefficient C_F (Sutton eq. 3-30), may be negative at low P_c."""
    me = exit_mach(expansion_ratio, k)
    pe_pc = (1.0 + (k - 1.0) / 2.0 * me**2) ** (-k / (k - 1.0))
    gamma_fn = math.sqrt(k) * (2.0 / (k + 1.0)) ** ((k + 1.0) / (2.0 * (k - 1.0)))
    momentum = gamma_fn * math.sqrt(2.0 * k / (k - 1.0) * (1.0 - pe_pc ** ((k - 1.0) / k)))
    return float(momentum + expansion_ratio * (pe_pc - pa / pc))


@dataclass(slots=True)
class BurnResult:
    """Time histories from :func:`simulate_burn` (SI units, t from ignition)."""

    t: np.ndarray
    pressure: np.ndarray  #: absolute chamber pressure, Pa
    thrust: np.ndarray  #: N
    mass_flow: np.ndarray  #: nozzle mass flow, kg/s
    web: np.ndarray  #: regression distance, m
    kn: np.ndarray
    motor: Motor
    burnout_time: float = field(default=math.nan)

    @property
    def total_impulse(self) -> float:
        return float(np.trapezoid(self.thrust, self.t))

    @property
    def peak_pressure(self) -> float:
        return float(self.pressure.max())

    @property
    def peak_thrust(self) -> float:
        return float(self.thrust.max())

    @property
    def expelled_mass(self) -> float:
        return float(np.trapezoid(self.mass_flow, self.t))


def simulate_burn(
    motor: Motor,
    dt: float = 1e-4,
    pa: float = P_ATM,
    cf_override: float | None = None,
    max_time: float = 20.0,
) -> BurnResult:
    """Integrate the chamber mass balance from ignition to the end of tail-off.

    Uses classical RK4 with a fixed step ``dt`` (default 0.1 ms, well below
    the ~5 ms chamber filling time constant of a small motor). The run stops
    once the grain is consumed and chamber pressure has decayed to within 1 %
    of ambient. ``cf_override`` fixes C_F (used by tests to check the closed
    form I = C_F c* m_p).
    """
    prop, grain, noz = motor.propellant, motor.grain, motor.nozzle
    at = noz.throat_area
    c_star = prop.c_star
    rt = (c_star * prop.gamma_fn) ** 2  # R T0 consistent with delivered c*
    v_case = math.pi / 4.0 * motor.chamber_d**2 * motor.chamber_length
    if grain.volume() >= v_case:
        raise ValueError("grain does not fit in the chamber; check diameters and lengths")
    rho = prop.density

    def deriv(pc: float, x: float) -> tuple[float, float]:
        ab = grain.burn_area(x)
        r = prop.rate(pc) if ab > 0.0 else 0.0
        v_free = v_case - grain.volume(x)
        m_gen = rho * ab * r
        m_out = pc * at / c_star
        dpc = (rt * (m_gen - m_out) - pc * ab * r) / v_free
        return dpc, r

    pc, x, t = pa, 0.0, 0.0
    ts, ps, xs = [t], [pc], [x]
    burnout = math.nan
    while t < max_time:
        k1p, k1x = deriv(pc, x)
        k2p, k2x = deriv(pc + 0.5 * dt * k1p, x + 0.5 * dt * k1x)
        k3p, k3x = deriv(pc + 0.5 * dt * k2p, x + 0.5 * dt * k2x)
        k4p, k4x = deriv(pc + dt * k3p, x + dt * k3x)
        pc = max(pc + dt / 6.0 * (k1p + 2 * k2p + 2 * k3p + k4p), pa)
        x = min(x + dt / 6.0 * (k1x + 2 * k2x + 2 * k3x + k4x), grain.web)
        t += dt
        ts.append(t)
        ps.append(pc)
        xs.append(x)
        if math.isnan(burnout) and x >= grain.web:
            burnout = t
        if not math.isnan(burnout) and pc < pa * 1.01:
            break

    t_arr, p_arr, x_arr = np.array(ts), np.array(ps), np.array(xs)
    eps = noz.expansion_ratio
    if cf_override is not None:
        cf = np.full_like(p_arr, cf_override)
        eff = 1.0
    else:
        cf = np.array([thrust_coefficient(p, pa, eps, prop.k) for p in p_arr])
        eff = noz.efficiency * noz.divergence_factor
    thrust = np.maximum(eff * cf * p_arr * at, 0.0)
    mdot = p_arr * at / c_star
    kn = np.array([grain.burn_area(xi) for xi in x_arr]) / at
    return BurnResult(t_arr, p_arr, thrust, mdot, x_arr, kn, motor, burnout)


def knsb_38mm_2grain() -> Motor:
    """Default demo motor: a 38 mm, two-segment KNSB BATES motor (an H130).

    Dimensions follow a typical amateur 38 mm build (33 mm grains in a
    phenolic liner, 12.7 mm cores, 60 mm segments).
    """
    return Motor(
        name="KNSB 38 mm 2-grain BATES",
        propellant=KNSB,
        grain=BatesGrain(segments=2, outer_d=0.033, core_d=0.0127, length=0.060),
        nozzle=Nozzle(throat_d=0.0060, exit_d=0.014, efficiency=0.85),
        chamber_d=0.0345,
        chamber_length=0.130,
        # Nominal 38 mm reloadable-style aluminium case: used only for .eng export.
        case_od=0.038,
        case_length=0.180,
        hardware_mass=0.290,
    )


PRESETS = {"knsb-38-2g": knsb_38mm_2grain}

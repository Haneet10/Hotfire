"""Validation against published data (see docs/validation.md for the method)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from hotfire import validation as v
from hotfire.ballistics import Nozzle, knsb_38mm_2grain, simulate_burn
from hotfire.cli import main
from hotfire.report import Prediction
from hotfire.simulate import SimulatedStand

# ----------------------------------------------------------------- certified motors


def test_every_certified_curve_parses_and_matches_its_label() -> None:
    """The reference data itself: each published curve integrates to its printed impulse."""
    for m in v.CERTIFIED:
        eng = v.load_certified(m)
        assert eng.t[-1] > 1.0 and eng.thrust[-1] == 0.0
        if m.label_impulse is not None:
            assert eng.total_impulse == pytest.approx(m.label_impulse, rel=0.005)
        # The printed average thrust is the curve's NFPA average, give or take rounding
        # and the maker's own burn-time rule (within 3.5 %).
        ref = Prediction.from_curve(np.array([0.0, *eng.t]), np.array([0.0, *eng.thrust]))
        assert ref.average_thrust == pytest.approx(m.label_average, rel=0.035)


@pytest.mark.parametrize(
    "motor", v.CERTIFIED, ids=lambda m: f"{m.maker.split()[0]}-{m.designation}"
)
def test_stand_measures_certified_motor(motor: v.CertifiedMotor) -> None:
    c = next(c for c in v.certified_checks() if c.motor is motor)
    # Against the certified curve: the measurement chain loses almost nothing.
    assert abs(c.impulse_error) < 0.005
    assert abs(c.average_reference_error) < 0.01
    assert abs(c.burn_time_error) < 0.01
    # Against the label printed on the motor.
    if motor.label_impulse is not None:
        assert abs(c.label_impulse_error or 0.0) < 0.01
    assert abs(c.average_error) < 0.035
    assert c.class_matches or c.on_class_edge
    assert c.passed


def test_class_edge_is_flagged_only_near_a_boundary() -> None:
    by_name = {c.motor.designation + c.motor.maker: c for c in v.certified_checks()}
    k360 = by_name["K360Cesaroni"]
    # 1281 N·s is 0.08 % above the K boundary at 1280 N·s, so a 0.1 % shortfall reads J.
    assert k360.on_class_edge and k360.report.motor_class.letter == "J"
    assert not by_name["L851Cesaroni"].on_class_edge


def test_cell_sizing_follows_the_hx711_ratiometric_formula() -> None:
    kg, sensors = v.cell_for(405.0)
    assert kg == 100  # 2 x 405 N = 810 N fits a 100 kg (981 N) cell, not 50 kg
    # 2^24 * 128 * 2 mV/V / (100 kg * g0): the stand's default 4 302 counts/N is this cell.
    assert sensors.counts_per_newton == pytest.approx(4379.6, abs=0.1)
    assert v.cell_for(1354.0)[0] == 300
    with pytest.raises(ValueError, match="no standard cell"):
        v.cell_for(5000.0)


def test_curve_override_fires_the_given_curve() -> None:
    t = np.array([0.0, 0.1, 1.9, 2.0])
    f = np.array([0.0, 100.0, 100.0, 0.0])
    stand = SimulatedStand(curve=(t, f))
    burn = stand.burn()
    assert burn.total_impulse == pytest.approx(190.0)
    with pytest.raises(ValueError, match="increasing"):
        SimulatedStand(curve=(t[::-1], f)).burn()


# ------------------------------------------------------------ measured static fires


def test_divergence_factor() -> None:
    assert Nozzle(0.01, 0.02).divergence_factor == 1.0
    # Sutton: a 15° half-angle cone keeps 98.3 % of the axial momentum.
    assert Nozzle(0.01, 0.02, divergence_deg=15.0).divergence_factor == pytest.approx(
        0.98296, abs=1e-5
    )


def test_demo_motor_is_unchanged_by_the_divergence_option() -> None:
    # The demo nozzle lumps divergence into its efficiency; its impulse is pinned elsewhere.
    burn = simulate_burn(knsb_38mm_2grain(), dt=2e-4)
    assert burn.total_impulse == pytest.approx(170.8, abs=0.5)


def test_ocean_water_burn_rate_conversion() -> None:
    # openMotor's a = 1.467e-5 m/s/Pa^n at n = 0.382; at 3 MPa: a P^n.
    prop = v.ocean_water()
    expected = 1.467e-5 * (3e6**0.382)
    assert prop.rate(3e6) == pytest.approx(expected, rel=1e-9)


def test_published_propellant_mass_is_reproduced() -> None:
    for fire in v.STATIC_FIRES:
        assert fire.motor(1.0).propellant_mass == pytest.approx(fire.propellant_mass, rel=0.005)


def test_c_star_efficiency_fit_is_physical_and_converged() -> None:
    sv = v.static_fire_validation()
    assert 0.94 < sv.c_star_efficiency < 1.0
    cal = sv.fitted[v.CALIBRATION_FIRE]
    assert cal.calibration
    assert abs(cal.error("isp")) < 0.002


def test_model_predicts_the_second_firing() -> None:
    """Fitted on test 1, the model predicts test 2 about as well as openMotor does."""
    sv = v.static_fire_validation()
    pred = sv.fitted[1]
    assert not pred.calibration
    for key in ("average_thrust", "burn_time", "isp", "peak_pressure"):
        assert abs(pred.error(key)) < 0.12, key
    for key in ("average_thrust", "burn_time", "isp"):
        om = getattr(pred.fire.openmotor, key) / getattr(pred.fire.measured, key) - 1.0
        assert abs(pred.error(key) - om) < 0.03, key
    # Direction matters: the smaller throat raises pressure and thrust, as measured.
    t1, t2 = sv.fitted
    assert t2.model.peak_pressure > 1.5 * t1.model.peak_pressure  # measured: 2.05x
    assert t2.model.average_thrust > t1.model.average_thrust
    assert t2.model.burn_time < t1.model.burn_time


def test_nominal_run_needs_no_fit() -> None:
    sv = v.static_fire_validation()
    for p in sv.nominal:
        assert math.isfinite(p.model.isp)
        assert p.model.isp > p.fire.measured.isp  # c* efficiency 1 over-predicts


def test_validate_cli_quick(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate", "--quick"]) == 0
    out = capsys.readouterr().out
    assert "3 of 3 pass" in out
    assert "Cesaroni K360" in out and "class edge" in out

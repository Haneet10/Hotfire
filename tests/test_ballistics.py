"""Internal ballistics against closed-form results and textbook values."""

import math

import numpy as np
import pytest

from hotfire.ballistics import (
    KNSB,
    BatesGrain,
    area_mach_ratio,
    exit_mach,
    knsb_38mm_2grain,
    simulate_burn,
    thrust_coefficient,
)


def test_area_mach_table() -> None:
    # NACA 1135 isentropic table, k = 1.4.
    assert area_mach_ratio(2.0, 1.4) == pytest.approx(1.6875, abs=1e-4)
    assert area_mach_ratio(3.0, 1.4) == pytest.approx(4.2346, abs=1e-4)
    assert exit_mach(1.6875, 1.4) == pytest.approx(2.0, abs=1e-6)


def test_sonic_vacuum_thrust_coefficient() -> None:
    # Sonic exit in vacuum, k = 1.4: C_F = Γ√(2k/(k-1)·(1-2/(k+1))) + (2/(k+1))^(k/(k-1)) = 1.2679
    assert thrust_coefficient(1e6, 0.0, 1.0, 1.4) == pytest.approx(1.2679, abs=1e-4)


def test_optimum_expansion_has_no_pressure_term() -> None:
    k, eps = 1.2, 8.0
    me = exit_mach(eps, k)
    pe_pc = (1 + (k - 1) / 2 * me**2) ** (-k / (k - 1))
    pc = 5e6
    cf = thrust_coefficient(pc, pe_pc * pc, eps, k)
    gamma_fn = math.sqrt(k) * (2 / (k + 1)) ** ((k + 1) / (2 * (k - 1)))
    expected = gamma_fn * math.sqrt(2 * k / (k - 1) * (1 - pe_pc ** ((k - 1) / k)))
    assert cf == pytest.approx(expected, rel=1e-9)


def test_knsb_characteristic_velocity() -> None:
    # Nakka quotes an ideal c* of about 909 m/s for KNSB.
    assert KNSB.c_star_ideal == pytest.approx(909.0, rel=0.01)


def test_burn_rate_table_is_nearly_continuous() -> None:
    for _lo, hi, *_ in KNSB.burn_rate[:-1]:
        below = KNSB.rate(hi * 1e6 * (1 - 1e-9))
        above = KNSB.rate(hi * 1e6 * (1 + 1e-9))
        assert above == pytest.approx(below, rel=0.04)
    # Spot value: 10.708 * 0.5^0.625 mm/s at 0.5 MPa.
    assert KNSB.rate(0.5e6) == pytest.approx(10.708e-3 * 0.5**0.625)


def test_bates_geometry_hand_calc() -> None:
    g = BatesGrain(segments=1, outer_d=0.05, core_d=0.02, length=0.1)
    core = math.pi * 0.02 * 0.1
    ends = 2 * math.pi / 4 * (0.05**2 - 0.02**2)
    assert g.burn_area(0.0) == pytest.approx(core + ends)
    assert g.web == pytest.approx(0.015)
    assert g.burn_area(g.web) == 0.0
    assert g.volume() == pytest.approx(math.pi / 4 * (0.05**2 - 0.02**2) * 0.1)


@pytest.fixture(scope="module")
def burn():  # type: ignore[no-untyped-def]
    return simulate_burn(knsb_38mm_2grain())


def test_mass_is_conserved(burn) -> None:  # type: ignore[no-untyped-def]
    assert burn.expelled_mass == pytest.approx(burn.motor.propellant_mass, rel=0.005)


def test_impulse_closed_form_with_fixed_cf() -> None:
    """With constant C_F, I = C_F c* m_p exactly (mass balance + F = C_F P_c A_t)."""
    motor = knsb_38mm_2grain()
    cf = 1.4
    r = simulate_burn(motor, cf_override=cf)
    expected = cf * motor.propellant.c_star * motor.propellant_mass
    assert r.total_impulse == pytest.approx(expected, rel=0.005)


def test_quasi_steady_pressure_matches_equilibrium(burn) -> None:  # type: ignore[no-untyped-def]
    """Mid-burn P_c equals the closed-form equilibrium (ρ a c* Kn)^(1/(1-n))."""
    i = int(np.searchsorted(burn.t, 0.6))
    pc, kn = burn.pressure[i], burn.kn[i]
    prop = burn.motor.propellant
    row = next(r for r in prop.burn_rate if r[0] <= pc / 1e6 < r[1])
    _, _, a, n = row
    a_si = a * 1e-3 / (1e6**n)
    p_eq = (prop.density * a_si * prop.c_star * kn) ** (1 / (1 - n))
    assert pc == pytest.approx(p_eq, rel=0.03)


def test_demo_motor_is_an_h(burn) -> None:  # type: ignore[no-untyped-def]
    assert 160 < burn.total_impulse < 320
    assert 2.5e6 < burn.peak_pressure < 6e6
    assert burn.thrust[-1] < 0.05 * burn.peak_thrust  # tail-off decays to ambient


def test_grain_must_fit() -> None:
    from dataclasses import replace

    motor = replace(knsb_38mm_2grain(), chamber_length=0.05)
    with pytest.raises(ValueError, match="fit"):
        simulate_burn(motor)

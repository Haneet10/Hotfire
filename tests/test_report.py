"""Post-fire report: model comparison, RDP thinning and the RASP .eng format."""

from pathlib import Path

import numpy as np
import pytest

from hotfire.analysis import analyze
from hotfire.ballistics import knsb_38mm_2grain, simulate_burn
from hotfire.capture import TestRecord, from_wire
from hotfire.cli import main
from hotfire.report import (
    EngMotor,
    Prediction,
    compare,
    eng_from_record,
    parse_eng,
    simplify,
    thin,
)
from hotfire.simulate import SimulatedStand


def record_from(t: np.ndarray, f: np.ndarray) -> TestRecord:
    n = len(t)
    z = np.zeros(n, dtype=bool)
    i = np.zeros(n, dtype=np.int64)
    return TestRecord(t, f, np.full(n, 20.0), i, z, z, z, i)


@pytest.fixture(scope="module")
def model() -> Prediction:
    burn = simulate_burn(knsb_38mm_2grain(), dt=2e-4)
    return Prediction.from_curve(burn.t, burn.thrust)


def model_record(pred: Prediction, ignition: float, gain: float = 1.0) -> TestRecord:
    t = np.arange(0.0, ignition + 3.0, 1e-3)
    return record_from(t, gain * np.interp(t - ignition, pred.t, pred.thrust, left=0, right=0))


# ---------------------------------------------------------------- comparison


def test_prediction_reduces_like_a_record(model: Prediction) -> None:
    rep = analyze(model_record(model, 2.0))
    assert rep.total_impulse == pytest.approx(model.total_impulse, rel=1e-3)
    assert rep.burn_time == pytest.approx(model.burn_time, abs=2e-3)
    assert model.average_thrust == pytest.approx(model.total_impulse / model.burn_time)


def test_identical_curve_scores_perfectly(model: Prediction) -> None:
    rec = model_record(model, 2.0)
    cmp = compare(rec, analyze(rec), model)
    assert cmp.shift == pytest.approx(2.0, abs=1.5e-3)
    assert cmp.impulse_ratio == pytest.approx(1.0, abs=2e-3)
    assert cmp.peak_ratio == pytest.approx(1.0, abs=1e-3)
    assert cmp.nrmse < 0.01


def test_underperforming_motor(model: Prediction) -> None:
    rec = model_record(model, 1.5, gain=0.9)
    cmp = compare(rec, analyze(rec), model)
    assert cmp.impulse_ratio == pytest.approx(0.9, abs=2e-3)
    assert cmp.peak_ratio == pytest.approx(0.9, abs=1e-3)
    assert cmp.burn_time_ratio == pytest.approx(1.0, abs=3e-3)
    # The 10 % deficit shows up as a ~10 % rms deviation from the model.
    assert 0.08 < cmp.nrmse < 0.12


def test_alignment_absorbs_filter_lag(model: Prediction) -> None:
    rec = model_record(model, 2.0)
    # First-order low-pass, tau = 10 ms: the load cell responds late.
    y = np.empty_like(rec.thrust)
    a = 1e-3 / (10e-3 + 1e-3)
    acc = 0.0
    for i, x in enumerate(rec.thrust):
        acc += a * (x - acc)
        y[i] = acc
    lagged = record_from(rec.t, y)
    cmp = compare(lagged, analyze(lagged), model)
    assert 0.003 <= cmp.lag <= 0.012
    assert cmp.nrmse < 0.06


def test_simulated_stand_matches_its_model(model: Prediction) -> None:
    rec = from_wire(SimulatedStand().run()[0])
    cmp = compare(rec, analyze(rec), model)
    assert cmp.impulse_ratio == pytest.approx(1.0, abs=0.01)
    assert cmp.nrmse < 0.03
    assert len(cmp.t) == len(cmp.measured) == len(cmp.predicted)


# ---------------------------------------------------------------- thinning


def test_simplify_line_and_triangle() -> None:
    t = np.linspace(0, 1, 11)
    assert simplify(t, 2 * t, 1e-9) == [0, 10]
    tri = 1 - np.abs(t - 0.5)
    assert simplify(t, tri, 1e-9) == [0, 5, 10]


def test_thin_limits_points_and_keeps_ends() -> None:
    t = np.linspace(0, 2, 400)
    f = 100 + 10 * np.sin(7 * t)
    f[-1] = 0.0
    idx = thin(t, f, 20)
    assert len(idx) <= 20 and idx[0] == 0 and idx[-1] == 399
    assert idx == sorted(idx)
    assert thin(t[:10], f[:10], 32) == list(range(10))
    with pytest.raises(ValueError):
        thin(t, f, 2)


# ---------------------------------------------------------------- .eng


ENG = """; A hand-made trapezoid: 0.1 s ramp to 100 N, hold to 0.9 s, 0.1 s ramp down.
; I = 100 N x 0.9 s = 90 N·s exactly.
Test-G90 29 124 P 0.0500 0.1200 Hand Made
   0.1 100
   0.9 100
   1.0 0
"""


def test_parse_hand_made_eng() -> None:
    m = parse_eng(ENG)
    assert (m.name, m.diameter_mm, m.length_mm, m.delays) == ("Test-G90", 29, 124, "P")
    assert (m.propellant_kg, m.total_kg, m.manufacturer) == (0.05, 0.12, "Hand Made")
    assert m.total_impulse == pytest.approx(90.0)
    assert m.burn_time == 1.0
    assert m.comments[1].startswith("I = 100 N")


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("X 29 124 P 0.05\n 0.1 10\n 0.2 0\n", "header"),
        ("X 29 124 P 0.05 0.1 M\n 0.2 10\n 0.1 0\n", "increase"),
        ("X 29 124 P 0.05 0.1 M\n 0.1 10\n 0.2 5\n", "zero-thrust"),
        ("; only a comment\n", "no motor"),
    ],
)
def test_parse_eng_rejects_bad_files(text: str, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        parse_eng(text)


def test_eng_from_simulated_fire_round_trips() -> None:
    motor = knsb_38mm_2grain()
    rec = from_wire(SimulatedStand().run()[0])
    rep = analyze(rec, propellant_mass=motor.propellant_mass)
    eng = eng_from_record(rec, rep, motor=motor, source="sim.bin")
    text = eng.text()
    assert text.isascii()
    back = parse_eng(text)
    header = next(line for line in text.splitlines() if not line.startswith(";"))
    assert header.split() == ["Hotfire-H127", "38", "180", "P", "0.1529", "0.4429", "Hotfire"]
    assert len(back.t) <= 32 and back.thrust[-1] == 0.0
    assert all(b > a for a, b in zip(back.t, back.t[1:], strict=False))
    assert back.t[-1] == pytest.approx(rep.burn_time, abs=1e-4)
    # Thinning to 32 points keeps total impulse within 1 % of the full record.
    assert back.total_impulse == pytest.approx(rep.total_impulse, rel=0.01)
    assert isinstance(back, EngMotor)


def test_eng_without_motor_says_size_is_unknown() -> None:
    rec = from_wire(SimulatedStand().run()[0])
    eng = eng_from_record(rec, analyze(rec), max_points=12)
    assert eng.diameter_mm == 0 and len(eng.t) <= 12
    assert any("case size unknown" in c for c in eng.comments)


def test_cli_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cap = tmp_path / "fire.bin"
    assert main(["sim", "-o", str(cap)]) == 0
    capsys.readouterr()
    assert main(["report", str(cap)]) == 0
    out = capsys.readouterr().out
    assert "Measured vs predicted" in out and "Curve deviation" in out
    eng = parse_eng((tmp_path / "fire.eng").read_text())
    assert eng.name == "Hotfire-H127"
    out_eng = tmp_path / "other.eng"
    assert main(["report", str(cap), "--no-model", "--eng", str(out_eng), "--points", "16"]) == 0
    assert "Measured vs predicted" not in capsys.readouterr().out
    assert len(parse_eng(out_eng.read_text()).t) <= 16

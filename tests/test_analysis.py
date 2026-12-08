"""Data reduction: burn window, impulse, classes, and the full pipeline."""

import numpy as np
import pytest

from hotfire import capture
from hotfire.analysis import analyze, burn_window, impulse_class, integrate_window
from hotfire.capture import TestRecord
from hotfire.simulate import SimulatedStand


@pytest.mark.parametrize(
    ("impulse", "letter"),
    [
        (0.5, "1/4A"),
        (0.625, "1/4A"),
        (1.0, "1/2A"),
        (1.26, "A"),
        (2.5, "A"),
        (2.51, "B"),
        (5.0, "B"),
        (10.0, "C"),
        (40.0, "E"),
        (160.0, "G"),
        (160.1, "H"),
        (320.0, "H"),
        (640.1, "J"),
        (40960.0, "O"),
    ],
)
def test_impulse_classes(impulse: float, letter: str) -> None:
    assert impulse_class(impulse).letter == letter


def test_class_fraction_and_limits() -> None:
    assert impulse_class(240.0).percent == pytest.approx(50.0)
    with pytest.raises(ValueError):
        impulse_class(50_000.0)
    with pytest.raises(ValueError):
        impulse_class(0.0)


def triangle() -> tuple[np.ndarray, np.ndarray]:
    t = np.linspace(0.0, 3.0, 3001)
    f = np.clip(100.0 * (1.0 - np.abs(t - 1.5)), 0.0, None)
    return t, f


def test_burn_window_on_triangle() -> None:
    t, f = triangle()
    t0, t1, _, _ = burn_window(t, f)
    assert t0 == pytest.approx(0.55, abs=1e-9)
    assert t1 == pytest.approx(2.45, abs=1e-9)
    # Area of the triangle (100 N·s) minus the two 5 % corners (0.125 N·s each).
    assert integrate_window(t, f, t0, t1) == pytest.approx(99.75, abs=1e-6)


def record_from(t: np.ndarray, f: np.ndarray) -> TestRecord:
    n = len(t)
    z = np.zeros(n, dtype=bool)
    return TestRecord(
        t, f, np.full(n, 20.0), np.zeros(n, dtype=np.int64), z, z, z, np.zeros(n, dtype=np.int64)
    )


def test_analyze_removes_baseline_and_rejects_noise() -> None:
    t, f = triangle()
    rep = analyze(record_from(t, f + 3.0))
    assert rep.baseline == pytest.approx(3.0)
    assert rep.total_impulse == pytest.approx(99.75, abs=1e-6)
    assert rep.average_thrust == pytest.approx(99.75 / 1.9)
    assert rep.designation == "G52"
    rng = np.random.default_rng(0)
    with pytest.raises(ValueError, match="no burn"):
        analyze(record_from(t, rng.normal(0, 1, len(t))))


@pytest.fixture(scope="module")
def sim():  # type: ignore[no-untyped-def]
    return SimulatedStand().run()


def test_pipeline_recovers_true_impulse(sim) -> None:  # type: ignore[no-untyped-def]
    wire, truth = sim
    rec = capture.from_wire(wire)
    assert rec.decode_errors == 0 and rec.dropped_samples == 0
    assert rec.sample_rate == pytest.approx(80.0, rel=1e-3)
    rep = analyze(rec, propellant_mass=truth.burn.motor.propellant_mass)
    # 80 SPS and the 5 % window cost a little impulse; the bound is 1 %.
    assert rep.total_impulse == pytest.approx(truth.burn.total_impulse, rel=0.01)
    assert rep.motor_class.letter == "H"
    assert rep.ignition_delay == pytest.approx(0.22, abs=0.02)
    assert rep.peak_temp is not None and rep.peak_temp > 40.0
    assert [e.reason.name for e in rec.events] == [
        "ARMED_OK",
        "FIRE_CMD",
        "COUNTDOWN_DONE",
        "FIRE_COMPLETE",
    ]


def test_relay_matches_firing_window(sim) -> None:  # type: ignore[no-untyped-def]
    wire, truth = sim
    rec = capture.from_wire(wire)
    on = rec.t[rec.relay]
    assert on[0] == pytest.approx(truth.fire_s, abs=0.0125)
    assert on[-1] - on[0] == pytest.approx(1.5, abs=0.02)


def test_corrupted_capture_still_analyses(sim) -> None:  # type: ignore[no-untyped-def]
    wire, truth = sim
    noisy = bytearray(wire)
    rng = np.random.default_rng(5)
    for i in rng.choice(len(noisy), 40, replace=False):
        noisy[i] ^= 0x5A
    rec = capture.from_wire(bytes(noisy))
    assert rec.decode_errors > 0 and rec.dropped_samples > 0
    rep = analyze(rec)
    assert rep.total_impulse == pytest.approx(truth.burn.total_impulse, rel=0.03)


def test_csv_round_trip(sim, tmp_path) -> None:  # type: ignore[no-untyped-def]
    rec = capture.from_wire(sim[0])
    path = tmp_path / "run.csv"
    capture.write_csv(rec, path)
    back = capture.read_csv(path)
    np.testing.assert_allclose(back.t, rec.t, atol=1e-6)
    np.testing.assert_allclose(back.thrust, rec.thrust, atol=1e-4)
    assert [e.describe() for e in back.events] == [e.describe() for e in rec.events]
    assert analyze(back).total_impulse == pytest.approx(analyze(rec).total_impulse, rel=1e-5)


def test_csv_needs_columns(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "bad.csv"
    path.write_text("a,b\n1,2\n")
    with pytest.raises(ValueError, match="t_s"):
        capture.read_csv(path)

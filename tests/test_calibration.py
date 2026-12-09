"""Two-point calibration maths and the wizard against a fake stand."""

from __future__ import annotations

import math
import struct

import numpy as np
import pytest

from hotfire import protocol as proto
from hotfire.ballistics import G0
from hotfire.calibration import Reading, apply, reading, run_wizard, two_point
from hotfire.interlock import Reason, State


def test_two_point_hand_calculation() -> None:
    # 2.000 kg on a cell reading 84 210 empty and 168 588 loaded:
    # slope = 84 378 / (2 * 9.80665) = 4302.0 counts/N.
    empty = Reading(84_210.0, 40.0, 240)
    loaded = Reading(84_210.0 + 4302.0 * 2 * G0, 41.0, 240)
    cal = two_point(empty, loaded, 2.0)
    assert cal.counts_per_newton == pytest.approx(4302.0, rel=1e-12)
    assert cal.zero_offset == 84_210
    assert cal.load_n == pytest.approx(19.6133)
    assert cal.resolution_n == pytest.approx(1 / 4302.0)
    assert cal.noise_n == pytest.approx(40.0 / 4302.0)
    # Two means, each with standard error ~2.6 counts, over an 84 375-count span.
    assert cal.slope_uncertainty == pytest.approx(
        math.hypot(40, 41) / math.sqrt(240) / (4302.0 * 2 * G0)
    )
    assert cal.thrust(84_210 + 4302) == pytest.approx(1.0)


def test_compression_mount_gives_negative_slope() -> None:
    cal = two_point(Reading(0.0, 30.0, 100), Reading(-42_000.0, 30.0, 100), 1.0)
    assert cal.counts_per_newton < 0
    assert cal.thrust(-4282.8) == pytest.approx(1.0, rel=1e-3)


@pytest.mark.parametrize(
    ("loaded_mean", "mass", "match"),
    [
        (84_300.0, 2.0, "only moved"),  # mass not on the cell
        (168_588.0, 0.0, "positive"),
        (168_588.0, float("nan"), "positive"),
        (84_210.0 + 5e7, 0.0001, "outside"),
    ],
)
def test_two_point_rejects_bad_input(loaded_mean: float, mass: float, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        two_point(Reading(84_210.0, 40.0, 240), Reading(loaded_mean, 40.0, 240), mass)


def test_reading_needs_enough_samples() -> None:
    r = reading(np.arange(100))
    assert r.mean == 49.5 and r.n == 100
    with pytest.raises(ValueError, match="streaming"):
        reading([1, 2, 3])


class FakeStand:
    """Streams HX711 samples for whatever load is on it; obeys CALIBRATE."""

    name = "fake stand"
    reconnects = 0

    def __init__(self, state: State = State.SAFE) -> None:
        self.mass_kg = 0.0
        self.state = state
        self.t = 0.0
        self.cpn = 4302.0
        self.zero = 84_210
        self.stored: tuple[float, int] | None = None
        self.rng = np.random.default_rng(1)
        self._out = b""
        self._seq = 0

    def clock(self) -> float:
        return self.t

    def read(self, timeout: float) -> bytes:
        self.t += timeout
        frames: list[proto.Frame] = []
        for _ in range(round(timeout * 80)):
            self._seq += 1
            raw = self.zero + self.mass_kg * G0 * self.cpn + self.rng.normal(0, 40)
            sample = proto.Sample(self._seq, 0, round(raw), 72, int(self.state), proto.Flags(0))
            frames.append(sample)
        out = self._out + b"".join(proto.encode(f) for f in frames)
        self._out = b""
        return out

    def write(self, data: bytes) -> bool:
        frame = proto.decode(data)
        assert isinstance(frame, proto.Calibrate)
        if self.state != State.SAFE:
            reply: proto.Frame = proto.Event(1, 0, self.state, self.state, Reason.REFUSED_STATE)
        else:
            f32 = struct.unpack("<f", struct.pack("<f", frame.counts_per_newton))[0]
            self.stored = (f32, frame.zero_offset)
            reply = proto.Hello(1, 0, 1, 80, f32, frame.zero_offset)
        self._out += proto.encode(reply)
        return True

    def close(self) -> None:
        pass


def test_wizard_end_to_end() -> None:
    stand = FakeStand()
    answers = iter(["", "", "y"])
    lines: list[str] = []

    def ask(prompt: str) -> str:
        answer = next(answers)
        if prompt.strip() == "":  # the Enter prompts: change the load after step 1
            stand.mass_kg = 0.0 if len(lines) < 2 else 2.0
        return answer

    cal = run_wizard(stand, 2.0, seconds=2.0, ask=ask, say=lines.append, clock=stand.clock)
    assert cal is not None
    assert cal.counts_per_newton == pytest.approx(4302.0, rel=2e-3)
    assert abs(cal.zero_offset - 84_210) < 10
    assert stand.stored is not None and stand.stored[1] == cal.zero_offset
    assert any("confirmed" in line for line in lines)


def test_wizard_can_be_declined() -> None:
    stand = FakeStand()
    step = iter([0.0, 1.0])

    def ask(prompt: str) -> str:
        if "Store" in prompt:
            return "n"
        stand.mass_kg = next(step)
        return ""

    quiet = lambda s: None  # noqa: E731
    assert run_wizard(stand, 1.0, seconds=1.0, ask=ask, say=quiet, clock=stand.clock) is None
    assert stand.stored is None


def test_apply_reports_refusal() -> None:
    stand = FakeStand(state=State.ARMED)
    cal = two_point(Reading(0.0, 30.0, 100), Reading(43_000.0, 30.0, 100), 1.0)
    with pytest.raises(RuntimeError, match="needs SAFE"):
        apply(stand, cal, clock=stand.clock)

"""Firmware in the loop: the C++ stand code's capture, analysed by Python.

Builds ``firmware/sitl`` (the real drivers, interlock and protocol running
on pin-level chip models), lets it fire a motor, and checks that the Python
decoder and analyser read its bytes exactly as they would a real board's.
Skipped when no C++ compiler is installed.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from hotfire.analysis import analyze
from hotfire.capture import load
from hotfire.interlock import Reason, State

FIRMWARE = Path(__file__).resolve().parent.parent / "firmware"

pytestmark = pytest.mark.skipif(
    shutil.which("make") is None or shutil.which("g++") is None, reason="needs make and g++"
)


@pytest.fixture(scope="module")
def sitl_run(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, float]:
    subprocess.run(
        ["make", "-C", str(FIRMWARE), "sitl", "SAN="], check=True, capture_output=True, text=True
    )
    cap = tmp_path_factory.mktemp("sitl") / "sitl.bin"
    out = subprocess.run(
        [str(FIRMWARE / "build" / "sitl"), str(cap)], check=True, capture_output=True, text=True
    )
    return cap, float(out.stdout.strip())


def test_firmware_capture_decodes_cleanly(sitl_run: tuple[Path, float]) -> None:
    rec = load(sitl_run[0])
    assert rec.decode_errors == 0 and rec.dropped_samples == 0
    assert rec.calibrated and rec.hello is not None and rec.hello.sample_hz == 80
    assert rec.sample_rate == pytest.approx(80.0, rel=1e-3)
    flow = [(ev.dst, ev.reason) for ev in rec.events]
    assert flow == [
        (State.ARMED, Reason.ARMED_OK),
        (State.COUNTDOWN, Reason.FIRE_CMD),
        (State.FIRING, Reason.COUNTDOWN_DONE),
        (State.SAFE, Reason.FIRE_COMPLETE),
    ]
    # Relay set in exactly the samples taken during the 1.5 s fire pulse.
    assert 119 <= int(rec.relay.sum()) <= 121


def test_firmware_capture_analysis_matches_model(sitl_run: tuple[Path, float]) -> None:
    cap, model_impulse = sitl_run
    rep = analyze(load(cap))
    assert rep.total_impulse == pytest.approx(model_impulse, rel=0.01)
    assert rep.motor_class.letter == "H"
    assert rep.ignition_delay == pytest.approx(0.22, abs=0.02)

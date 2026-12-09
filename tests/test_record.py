"""Session folders: raw capture, derived CSV, metadata and live status."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from hotfire import protocol as proto
from hotfire.interlock import State
from hotfire.link import SimLink
from hotfire.record import Recorder, record, session_folder, slugify


def test_session_folder_names_are_unique(tmp_path: Path) -> None:
    now = datetime(2026, 12, 9, 20, 41, 7, tzinfo=UTC)
    a = session_folder(tmp_path, "H127 first light!", now)
    b = session_folder(tmp_path, "H127 first light!", now)
    assert a.name == "2026-12-09_204107_h127-first-light"
    assert b.name == "2026-12-09_204107_h127-first-light-2"
    assert slugify("  ///  ") == ""
    assert session_folder(tmp_path, "///", now).name == "2026-12-09_204107"


def test_record_simulated_fire(tmp_path: Path) -> None:
    link = SimLink(speed=0)
    seen: list[State] = []
    result = record(
        link,
        tmp_path,
        {"kind": "simulator"},
        name="sim",
        until=lambda: link.done,
        on_status=lambda st: seen.append(st.state),
    )
    meta = json.loads((result.folder / "session.json").read_text())
    assert meta == result.meta
    assert meta["files"] == {"raw": "raw.bin", "csv": "data.csv"}
    assert meta["device"]["sample_hz"] == 80
    assert meta["link"]["decode_errors"] == 0 and meta["link"]["dropped_frames"] == 0
    assert meta["burn"]["designation"] == "H127"
    assert abs(meta["burn"]["total_impulse_Ns"] - 171.1) < 1.0
    assert (result.folder / "raw.bin").stat().st_size == meta["link"]["bytes"]
    assert seen  # status callback ran at least once


def test_dry_run_has_no_burn(tmp_path: Path) -> None:
    frames = [proto.Hello(1, 0, 1, 80, 4302.0, 84210)]
    quiet = proto.Flags(0)
    frames += [proto.Sample(i + 2, i * 12500, 84210 + i % 3, 72, 0, quiet) for i in range(80)]
    wire = b"".join(proto.encode(f) for f in frames)

    class OneShot:
        name = "fake"
        reconnects = 0

        def __init__(self) -> None:
            self.sent = False

        def read(self, timeout: float) -> bytes:
            if self.sent:
                return b""
            self.sent = True
            return wire

        def write(self, data: bytes) -> bool:
            return True

        def close(self) -> None:
            pass

    link = OneShot()
    result = record(link, tmp_path, {"kind": "test"}, until=lambda: link.sent)
    assert result.meta["burn"] is None
    assert result.meta["samples"] == 80


def test_empty_capture_still_saves(tmp_path: Path) -> None:
    link = SimLink(speed=0)
    link.close()  # nothing will arrive
    result = record(link, tmp_path, {"kind": "simulator"}, until=lambda: True)
    assert "no sensor samples" in result.meta["note"]
    assert (result.folder / "raw.bin").exists()
    assert "csv" not in result.meta["files"]


def test_live_status_tracks_drops_and_thrust(tmp_path: Path) -> None:
    frames = [
        proto.Hello(1, 0, 1, 80, 100.0, 1000),
        proto.Sample(2, 12500, 1500, 80, 3, proto.Flags.RELAY),
        proto.Sample(5, 25000, 3000, 84, 3, proto.Flags.RELAY),  # seq 3 and 4 lost
    ]
    data = b"".join(proto.encode(f) for f in frames) + b"\x05garbage\x00"

    class Fixed:
        name = "fixed"

        def read(self, timeout: float) -> bytes:
            return data

        def write(self, data: bytes) -> bool:
            return True

        def close(self) -> None:
            pass

    folder = tmp_path / "s"
    folder.mkdir()
    rec = Recorder(Fixed(), folder, {})
    rec.pump()
    st = rec.status
    assert st.samples == 2 and st.dropped == 2 and st.errors == 1
    assert st.thrust_n == 20.0 and st.peak_n == 20.0 and st.temp_c == 21.0
    assert st.state == State.FIRING and st.calibrated

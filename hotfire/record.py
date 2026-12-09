"""Record a static fire into a self-describing session folder.

A session folder holds everything needed to trust and reproduce a test::

    sessions/2026-12-09_204107_h127-first-light/
        raw.bin        every byte the board sent, untouched (the evidence)
        data.csv       calibrated channels, events as comments
        session.json   when, from what, device calibration, link health, burn summary

``raw.bin`` is flushed several times a second, so a laptop that dies mid-test
still leaves a decodable capture behind. Everything else is derived from it
and can be regenerated with ``hotfire decode`` / ``hotfire analyze``.
"""

from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from . import __version__
from . import protocol as proto
from .analysis import analyze
from .capture import load, write_csv
from .interlock import State
from .link import Link


@dataclass(slots=True)
class LiveStatus:
    """What the operator sees while recording, refreshed a few times a second."""

    elapsed_s: float = 0.0
    frames: int = 0
    samples: int = 0
    errors: int = 0
    dropped: int = 0
    reconnects: int = 0
    thrust_n: float | None = None
    peak_n: float = 0.0
    temp_c: float | None = None
    state: State = State.SAFE
    flags: proto.Flags = field(default_factory=lambda: proto.Flags(0))
    calibrated: bool = False
    rate_hz: float = 0.0


@dataclass(slots=True)
class SessionResult:
    """Where a finished session went and what it contained."""

    folder: Path
    meta: dict[str, Any] = field(default_factory=dict)


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:48]


def session_folder(root: Path, name: str | None = None, now: datetime | None = None) -> Path:
    """A new, unique folder under ``root`` named by local time (and ``name``)."""
    now = now or datetime.now().astimezone()
    base = now.strftime("%Y-%m-%d_%H%M%S")
    if name and slugify(name):
        base += "_" + slugify(name)
    folder = root / base
    n = 2
    while folder.exists():
        folder = root / f"{base}-{n}"
        n += 1
    folder.mkdir(parents=True)
    return folder


class Recorder:
    """Pump bytes from a link into ``raw.bin`` while tracking live status."""

    FLUSH_EVERY_S = 0.25

    def __init__(
        self,
        link: Link,
        folder: Path,
        source: dict[str, Any],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.link = link
        self.folder = folder
        self.source = source
        self.started = datetime.now().astimezone()
        self._clock = clock
        self._t0 = clock()
        self._raw = (folder / "raw.bin").open("wb")
        self._last_flush = self._t0
        self._decoder = proto.StreamDecoder()
        self._seq = proto.Unwrapper(16)
        self._last_seq: int | None = None
        self._hello: proto.Hello | None = None
        self._rate_window: list[float] = []
        self.status = LiveStatus()
        self.bytes = 0

    def pump(self, timeout: float = 0.05) -> bytes:
        """Read once from the link; return the bytes (already saved)."""
        data = self.link.read(timeout)
        now = self._clock()
        if data:
            self._raw.write(data)
            self.bytes += len(data)
            for frame in self._decoder.feed(data):
                self._update(frame, now)
        if now - self._last_flush >= self.FLUSH_EVERY_S:
            self._raw.flush()
            self._last_flush = now
        st = self.status
        st.elapsed_s = now - self._t0
        st.errors = self._decoder.errors
        st.reconnects = int(getattr(self.link, "reconnects", 0))
        return data

    def _update(self, frame: proto.Frame, now: float) -> None:
        st = self.status
        st.frames += 1
        seq = self._seq(frame.seq)
        if self._last_seq is not None and seq > self._last_seq + 1:
            st.dropped += seq - self._last_seq - 1
        self._last_seq = seq
        if isinstance(frame, proto.Hello):
            self._hello = frame
            st.calibrated = True
        elif isinstance(frame, proto.Sample):
            st.samples += 1
            st.state = State(frame.state)
            st.flags = frame.flags
            st.temp_c = frame.temp_c
            if self._hello is not None:
                f = (frame.load_raw - self._hello.zero_offset) / self._hello.counts_per_newton
                st.thrust_n = f
                st.peak_n = max(st.peak_n, f)
            self._rate_window.append(now)
            cutoff = now - 2.0
            while self._rate_window and self._rate_window[0] < cutoff:
                self._rate_window.pop(0)
            if len(self._rate_window) > 1:
                span = self._rate_window[-1] - self._rate_window[0]
                st.rate_hz = (len(self._rate_window) - 1) / span if span > 0 else 0.0
        elif isinstance(frame, proto.Event):
            st.state = State(frame.to_state)

    def finish(self) -> SessionResult:
        """Close the capture, derive CSV and summary, write ``session.json``."""
        self._raw.close()
        ended = datetime.now().astimezone()
        raw_path = self.folder / "raw.bin"
        meta: dict[str, Any] = {
            "hotfire": __version__,
            "started": self.started.isoformat(timespec="seconds"),
            "ended": ended.isoformat(timespec="seconds"),
            "duration_s": round(self.status.elapsed_s, 3),
            "source": self.source,
            "files": {"raw": "raw.bin"},
            "link": {
                "bytes": self.bytes,
                "frames": self.status.frames,
                "decode_errors": self._decoder.errors,
                "dropped_frames": self.status.dropped,
                "reconnects": self.status.reconnects,
            },
            "device": None,
            "burn": None,
        }
        if self._hello is not None:
            h = self._hello
            meta["device"] = {
                "protocol": h.protocol,
                "sample_hz": h.sample_hz,
                "counts_per_newton": round(h.counts_per_newton, 4),
                "zero_offset": h.zero_offset,
            }
        try:
            record = load(raw_path)
        except ValueError as exc:
            meta["note"] = str(exc)
        else:
            write_csv(record, self.folder / "data.csv")
            meta["files"]["csv"] = "data.csv"
            meta["samples"] = len(record.t)
            meta["burn"] = _burn_summary(record)
        (self.folder / "session.json").write_text(json.dumps(meta, indent=2) + "\n")
        return SessionResult(self.folder, meta)


def _burn_summary(record: Any) -> dict[str, Any] | None:
    """Analysis of the capture, or None if no burn is in it (a dry run)."""
    if not record.calibrated or len(record.thrust) < 10:
        return None
    if float(record.thrust.max() - np.median(record.thrust)) < 5.0:  # nothing lit
        return None
    try:
        rep = analyze(record)
    except ValueError:
        return None

    def r(x: float | None, nd: int = 3) -> float | None:
        return None if x is None or not math.isfinite(x) else round(x, nd)

    return {
        "designation": rep.designation,
        "total_impulse_Ns": r(rep.total_impulse),
        "average_thrust_N": r(rep.average_thrust),
        "peak_thrust_N": r(rep.peak_thrust),
        "burn_time_s": r(rep.burn_time),
        "ignition_delay_s": r(rep.ignition_delay),
        "peak_temp_C": r(rep.peak_temp, 2),
    }


def record(
    link: Link,
    root: Path,
    source: dict[str, Any],
    *,
    name: str | None = None,
    duration: float | None = None,
    until: Callable[[], bool] | None = None,
    on_status: Callable[[LiveStatus], None] | None = None,
    status_hz: float = 4.0,
    clock: Callable[[], float] = time.monotonic,
) -> SessionResult:
    """Record until ``duration`` elapses, ``until()`` is true, or Ctrl+C.

    ``on_status`` is called ``status_hz`` times a second, never per frame, so a
    terminal or UI showing it stays calm.
    """
    rec = Recorder(link, session_folder(root, name), source, clock)
    next_status = 0.0
    try:
        while True:
            rec.pump(0.05)
            st = rec.status
            if on_status and st.elapsed_s >= next_status:
                on_status(st)
                next_status = st.elapsed_s + 1.0 / status_hz
            if duration is not None and st.elapsed_s >= duration:
                break
            if until is not None and until():
                break
    except KeyboardInterrupt:
        pass
    finally:
        link.close()
    return rec.finish()

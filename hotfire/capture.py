"""Turn a raw serial capture into calibrated, analysable test data."""

from __future__ import annotations

import csv
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import protocol as proto
from .interlock import Reason, State

CSV_COLUMNS = ("t_s", "thrust_N", "temp_C", "state", "key", "continuity", "relay", "raw")


@dataclass(slots=True)
class EventRecord:
    """A decoded interlock event with an unwrapped timestamp."""

    t_s: float
    src: State
    dst: State
    reason: Reason

    @property
    def refused(self) -> bool:
        return self.src == self.dst

    def describe(self) -> str:
        why = self.reason.name.lower().replace("_", " ")
        if self.refused:
            return f"{self.src.name} request refused ({why})"
        return f"{self.src.name} -> {self.dst.name} ({why})"


@dataclass(slots=True)
class TestRecord:
    """A complete static-fire record: calibrated channels plus events.

    Arrays are aligned per load-cell sample. ``thrust`` uses the device's
    stored calibration; :func:`hotfire.analysis.analyze` additionally removes
    the pre-fire baseline (tare drift).
    """

    __test__ = False  # not a pytest test class despite the name

    t: np.ndarray
    thrust: np.ndarray
    temp: np.ndarray
    state: np.ndarray
    key: np.ndarray
    continuity: np.ndarray
    relay: np.ndarray
    raw: np.ndarray
    events: list[EventRecord] = field(default_factory=list)
    hello: proto.Hello | None = None
    decode_errors: int = 0
    dropped_samples: int = 0
    calibrated: bool = True  #: False when a raw capture had no HELLO (thrust in counts)

    @property
    def sample_rate(self) -> float:
        if len(self.t) < 2:
            return float("nan")
        return float((len(self.t) - 1) / (self.t[-1] - self.t[0]))

    def fire_time(self) -> float | None:
        """Time the relay first closed (start of FIRING), if it did."""
        for ev in self.events:
            if ev.dst == State.FIRING and not ev.refused:
                return ev.t_s
        idx = np.flatnonzero(self.relay)
        return float(self.t[idx[0]]) if idx.size else None


def from_frames(frames: Iterable[proto.Frame], decode_errors: int = 0) -> TestRecord:
    """Assemble a :class:`TestRecord` from decoded frames."""
    unwrap_t = proto.Unwrapper(32)
    unwrap_seq = proto.Unwrapper(16)
    hello: proto.Hello | None = None
    rows: list[tuple[float, int, float, int, int]] = []
    events: list[EventRecord] = []
    last_seq: int | None = None
    gaps = 0
    for f in frames:
        seq = unwrap_seq(f.seq)
        if last_seq is not None and seq > last_seq + 1:
            gaps += seq - last_seq - 1
        last_seq = seq
        t = unwrap_t(f.t_us) / 1e6
        if isinstance(f, proto.Hello):
            hello = hello or f  # calibration is fixed for a session
        elif isinstance(f, proto.Sample):
            rows.append((t, f.load_raw, f.temp_c, f.state, int(f.flags)))
        elif isinstance(f, proto.Event):
            events.append(EventRecord(t, State(f.from_state), State(f.to_state), Reason(f.reason)))
    if not rows:
        raise ValueError("capture contains no sensor samples")
    arr = np.array(rows, dtype=float)
    raw = arr[:, 1].astype(np.int64)
    flags = arr[:, 4].astype(np.int64)
    if hello is not None:
        thrust = (raw - hello.zero_offset) / hello.counts_per_newton
    else:  # uncalibrated: tare on the first half second, report counts
        thrust = (raw - np.median(raw[: max(1, len(raw) // 20)])).astype(float)
    return TestRecord(
        t=arr[:, 0],
        thrust=thrust,
        temp=arr[:, 2],
        state=arr[:, 3].astype(np.int64),
        key=(flags & proto.Flags.KEY) != 0,
        continuity=(flags & proto.Flags.CONTINUITY) != 0,
        relay=(flags & proto.Flags.RELAY) != 0,
        raw=raw,
        events=events,
        hello=hello,
        decode_errors=decode_errors,
        dropped_samples=gaps,
        calibrated=hello is not None,
    )


def from_wire(data: bytes) -> TestRecord:
    """Decode a raw serial byte capture (the ``.bin`` files)."""
    dec = proto.StreamDecoder()
    frames = dec.feed(data)
    return from_frames(frames, dec.errors)


def write_csv(record: TestRecord, path: Path) -> None:
    """Write the calibrated channels as CSV (events go in ``# event`` comments)."""
    with path.open("w", newline="") as fh:
        if record.hello is not None:
            h = record.hello
            fh.write(f"# hotfire protocol={h.protocol} sample_hz={h.sample_hz} ")
            fh.write(f"counts_per_newton={h.counts_per_newton:.4f} zero_offset={h.zero_offset}\n")
        for ev in record.events:
            fh.write(f"# event t_s={ev.t_s:.4f} {ev.src.name} {ev.dst.name} {ev.reason.name}\n")
        w = csv.writer(fh)
        w.writerow(CSV_COLUMNS)
        for i in range(len(record.t)):
            w.writerow(
                (
                    f"{record.t[i]:.6f}",
                    f"{record.thrust[i]:.4f}",
                    f"{record.temp[i]:.2f}",
                    State(int(record.state[i])).name,
                    int(record.key[i]),
                    int(record.continuity[i]),
                    int(record.relay[i]),
                    int(record.raw[i]),
                )
            )


def read_csv(path: Path) -> TestRecord:
    """Read a CSV written by :func:`write_csv` (or any CSV with t_s, thrust_N)."""
    events: list[EventRecord] = []
    lines: list[str] = []
    with path.open() as fh:
        for line in fh:
            if line.startswith("# event"):
                parts = line.split()
                t = float(parts[2].split("=")[1])
                events.append(EventRecord(t, State[parts[3]], State[parts[4]], Reason[parts[5]]))
            elif not line.startswith("#") and line.strip():
                lines.append(line)
    reader = csv.DictReader(lines)
    if reader.fieldnames is None or not {"t_s", "thrust_N"} <= set(reader.fieldnames):
        raise ValueError(f"{path}: needs at least 't_s' and 'thrust_N' columns")
    rows = list(reader)
    if not rows:
        raise ValueError(f"{path}: no data rows")

    def col(name: str, default: float = 0.0) -> np.ndarray:
        return np.array([float(r.get(name) or default) for r in rows])

    state = np.array([State[r["state"]] if r.get("state") else State.SAFE for r in rows])
    return TestRecord(
        t=col("t_s"),
        thrust=col("thrust_N"),
        temp=col("temp_C", float("nan")),
        state=state.astype(np.int64),
        key=col("key").astype(bool),
        continuity=col("continuity").astype(bool),
        relay=col("relay").astype(bool),
        raw=col("raw").astype(np.int64),
        events=events,
    )


def load(path: Path) -> TestRecord:
    """Load a ``.bin`` raw capture or a ``.csv`` export, by extension."""
    if path.suffix.lower() == ".csv":
        return read_csv(path)
    return from_wire(path.read_bytes())

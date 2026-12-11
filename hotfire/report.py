"""Post-fire report: measured vs predicted thrust, and RASP ``.eng`` export.

Two jobs turn a reduced static fire into something useful downstream:

* **Measured vs predicted.** The ballistics model's thrust curve is placed on
  the record's clock by matching its 5 %-of-peak rise to the measured one,
  then nudged by up to ±40 ms (1 ms steps) to the least-squares best fit, which
  absorbs the load cell's filter lag. The ratios of impulse, peak thrust and
  burn time, and the normalised RMS deviation over the burn window, say how
  far the motor departed from its design.
* **RASP export.** A ``.eng`` file is the de-facto thrust-curve exchange
  format read by OpenRocket, RockSim and thrustcurve.org: ``;`` comments, one
  header line (``name diameter_mm length_mm delays prop_kg total_kg maker``)
  and ``time thrust`` pairs with the curve starting implicitly at (0, 0) and
  ending on a zero-thrust point. The measured curve inside the burn window is
  thinned with Ramer-Douglas-Peucker to at most ``max_points`` points (RASP
  tools historically cap a curve at 32), keeping total impulse within 1 %.

References: thrustcurve.org, *RASP engine file format*; U. Ramer (1972) and
D. Douglas & T. Peucker (1973) for the polyline simplification.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np

from .analysis import THRESHOLD, BurnReport, burn_window, integrate_window
from .ballistics import Motor
from .capture import TestRecord

ALIGN_SEARCH_S = 0.040  #: ± range of the least-squares time-shift refinement
ALIGN_STEP_S = 0.001
MAX_POINTS = 32


@dataclass(frozen=True, slots=True)
class Prediction:
    """Model thrust curve, time from ignition, and its own NFPA reduction."""

    t: np.ndarray
    thrust: np.ndarray
    total_impulse: float
    peak_thrust: float
    burn_time: float
    t_start: float  #: 5 % rise, s from ignition

    @property
    def average_thrust(self) -> float:
        return self.total_impulse / self.burn_time

    @classmethod
    def from_curve(cls, t: np.ndarray, thrust: np.ndarray) -> Prediction:
        t = np.asarray(t, dtype=float)
        f = np.asarray(thrust, dtype=float)
        t0, t1, _, _ = burn_window(t, f, THRESHOLD)
        return cls(t, f, integrate_window(t, f, t0, t1), float(f.max()), t1 - t0, t0)


@dataclass(frozen=True, slots=True)
class Comparison:
    """Measured thrust against the model on a shared time grid (record clock)."""

    t: np.ndarray  #: record times around the burn window
    measured: np.ndarray  #: N, baseline removed
    predicted: np.ndarray  #: N, model shifted onto the record clock
    shift: float  #: s, record time of the model's ignition
    lag: float  #: s, least-squares correction on top of the 5 %-rise alignment
    impulse_ratio: float
    peak_ratio: float
    burn_time_ratio: float
    average_ratio: float
    nrmse: float  #: rms(measured - predicted) / predicted average thrust, in window
    prediction: Prediction

    @property
    def residual(self) -> np.ndarray:
        out: np.ndarray = self.measured - self.predicted
        return out


def _model_at(pred: Prediction, t: np.ndarray, shift: float) -> np.ndarray:
    out: np.ndarray = np.interp(t - shift, pred.t, pred.thrust, left=0.0, right=0.0)
    return out


def compare(record: TestRecord, rep: BurnReport, pred: Prediction) -> Comparison:
    """Overlay the model on a reduced record and score the agreement."""
    lo, hi = rep.t_start - 0.25, rep.t_end + 0.5
    sel = (record.t >= lo) & (record.t <= hi)
    t = record.t[sel]
    meas = record.thrust[sel] - rep.baseline
    inside = (t >= rep.t_start) & (t <= rep.t_end)
    if inside.sum() < 3:
        raise ValueError("too few samples inside the burn window to compare")
    base = rep.t_start - pred.t_start
    steps = round(ALIGN_SEARCH_S / ALIGN_STEP_S)
    best_k, best_sse = 0, math.inf
    for k in range(-steps, steps + 1):
        d = meas[inside] - _model_at(pred, t[inside], base + k * ALIGN_STEP_S)
        sse = float(d @ d)
        if sse < best_sse - 1e-12:
            best_k, best_sse = k, sse
    shift = base + best_k * ALIGN_STEP_S
    model = _model_at(pred, t, shift)
    rms = math.sqrt(best_sse / int(inside.sum()))
    return Comparison(
        t=t,
        measured=meas,
        predicted=model,
        shift=shift,
        lag=best_k * ALIGN_STEP_S,
        impulse_ratio=rep.total_impulse / pred.total_impulse,
        peak_ratio=rep.peak_thrust / pred.peak_thrust,
        burn_time_ratio=rep.burn_time / pred.burn_time,
        average_ratio=rep.average_thrust / pred.average_thrust,
        nrmse=rms / pred.average_thrust,
        prediction=pred,
    )


# ---------------------------------------------------------------- RASP .eng


def simplify(t: np.ndarray, f: np.ndarray, epsilon: float) -> list[int]:
    """Ramer-Douglas-Peucker on a curve already scaled to unit time and thrust.

    Returns the kept indices in order; the first and last are always kept.
    """
    n = len(t)
    keep = [False] * n
    keep[0] = keep[n - 1] = True
    stack = [(0, n - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        dt, df = t[b] - t[a], f[b] - f[a]
        norm = math.hypot(dt, df) or 1.0
        best_i, best_d = -1, -1.0
        for i in range(a + 1, b):
            d = abs(df * (t[i] - t[a]) - dt * (f[i] - f[a])) / norm
            if d > best_d:
                best_i, best_d = i, d
        if best_d > epsilon:
            keep[best_i] = True
            stack.append((a, best_i))
            stack.append((best_i, b))
    return [i for i in range(n) if keep[i]]


def thin(t: np.ndarray, f: np.ndarray, max_points: int) -> list[int]:
    """Smallest RDP tolerance (bisection) that leaves at most ``max_points`` points."""
    if len(t) <= max_points:
        return list(range(len(t)))
    if max_points < 3:
        raise ValueError("a thrust curve needs at least 3 points")
    span_t = float(t[-1] - t[0]) or 1.0
    span_f = float(np.max(np.abs(f))) or 1.0
    ts = [(float(x) - float(t[0])) / span_t for x in t]
    fs = [float(y) / span_f for y in f]
    lo, hi = 0.0, 1.0
    best = simplify(np.asarray(ts), np.asarray(fs), hi)
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        idx = simplify(np.asarray(ts), np.asarray(fs), mid)
        if len(idx) <= max_points:
            hi, best = mid, idx
        else:
            lo = mid
    return best


@dataclass(slots=True)
class EngMotor:
    """One motor in a RASP ``.eng`` file."""

    name: str
    diameter_mm: float
    length_mm: float
    delays: str
    propellant_kg: float
    total_kg: float
    manufacturer: str
    t: list[float]
    thrust: list[float]
    comments: list[str] = field(default_factory=list)

    @property
    def total_impulse(self) -> float:
        """Impulse of the curve including the implicit (0, 0) start point, N·s."""
        ts = [0.0, *self.t]
        fs = [0.0, *self.thrust]
        return float(
            sum(0.5 * (fs[i] + fs[i + 1]) * (ts[i + 1] - ts[i]) for i in range(len(ts) - 1))
        )

    @property
    def burn_time(self) -> float:
        return self.t[-1] if self.t else 0.0

    def text(self) -> str:
        """Serialise to ``.eng`` text (CRLF-free, trailing newline)."""
        lines = [f"; {c}" if c else ";" for c in self.comments]
        lines.append(
            f"{self.name} {_mm(self.diameter_mm)} {_mm(self.length_mm)} {self.delays} "
            f"{self.propellant_kg:.4f} {self.total_kg:.4f} {self.manufacturer}"
        )
        lines += [f"   {t:.4f} {f:.2f}" for t, f in zip(self.t, self.thrust, strict=True)]
        return "\n".join(lines) + "\n"


def _mm(x: float) -> str:
    return f"{x:.0f}" if abs(x - round(x)) < 1e-6 else f"{x:.1f}"


_TOKEN = re.compile(r"\S+")


def parse_eng(text: str) -> EngMotor:
    """Parse the first motor in ``.eng`` text (the format OpenRocket reads)."""
    comments: list[str] = []
    header: list[str] | None = None
    ts: list[float] = []
    fs: list[float] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(";"):
            if header is None:
                comments.append(line[1:].strip())
            continue
        parts = _TOKEN.findall(line)
        if header is None:
            if len(parts) < 7:
                raise ValueError(f"bad .eng header (needs 7 fields): {line!r}")
            header = parts
            continue
        if len(parts) != 2:
            break  # next motor's header
        t, f = float(parts[0]), float(parts[1])
        if ts and t <= ts[-1]:
            raise ValueError(f".eng times must increase: {t} after {ts[-1]}")
        ts.append(t)
        fs.append(f)
        if f == 0.0:
            break
    if header is None or not ts:
        raise ValueError("no motor found in .eng text")
    if fs[-1] != 0.0:
        raise ValueError(".eng curve must end with a zero-thrust point")
    return EngMotor(
        name=header[0],
        diameter_mm=float(header[1]),
        length_mm=float(header[2]),
        delays=header[3],
        propellant_kg=float(header[4]),
        total_kg=float(header[5]),
        manufacturer=" ".join(header[6:]),
        t=ts,
        thrust=fs,
        comments=comments,
    )


def eng_from_record(
    record: TestRecord,
    rep: BurnReport,
    *,
    motor: Motor | None = None,
    propellant_kg: float | None = None,
    name: str | None = None,
    max_points: int = MAX_POINTS,
    source: str = "",
) -> EngMotor:
    """Build a RASP curve from the measured burn window.

    Time zero is the 5 % rise; samples inside the window keep their measured
    thrust (baseline removed, negative noise clipped) and the curve closes on
    ``(burn time, 0)``. Case size and masses come from ``motor`` when given.
    """
    inside = (record.t > rep.t_start) & (record.t < rep.t_end)
    t = np.concatenate((record.t[inside] - rep.t_start, [rep.burn_time]))
    f = np.concatenate((np.maximum(record.thrust[inside] - rep.baseline, 0.0), [0.0]))
    keep = thin(t, f, max_points)
    prop = propellant_kg if propellant_kg is not None else (motor.propellant_mass if motor else 0.0)
    total = prop + (motor.hardware_mass if motor else 0.0)
    comments = [
        f"{rep.designation} static fire reduced by hotfire (NFPA 1125, 5 % of peak window)",
        f"total impulse {rep.total_impulse:.1f} Ns, average {rep.average_thrust:.1f} N, "
        f"peak {rep.peak_thrust:.1f} N, burn {rep.burn_time:.3f} s",
        f"{len(keep)} of {len(t)} points kept (Ramer-Douglas-Peucker)",
    ]
    if source:
        comments.insert(1, f"source: {source}")
    if motor is None:
        comments.append("case size unknown: diameter and length are 0, edit before use")
    return EngMotor(
        name=name or f"Hotfire-{rep.designation}",
        diameter_mm=motor.case_od * 1e3 if motor else 0.0,
        length_mm=motor.case_length * 1e3 if motor else 0.0,
        delays="P",
        propellant_kg=prop,
        total_kg=total,
        manufacturer="Hotfire",
        t=[float(t[i]) for i in keep],
        thrust=[float(f[i]) for i in keep],
        comments=comments,
    )

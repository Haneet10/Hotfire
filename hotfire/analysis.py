"""Static-fire data reduction: impulse, burn time, motor class and designation.

Definitions follow the NAR Standards & Testing / NFPA 1125 conventions used
by motor certification bodies and thrustcurve.org:

* **Burn time** runs from the moment thrust first rises through 5 % of peak
  to the moment it last falls through 5 % of peak (linear interpolation
  between samples).
* **Total impulse** is the integral of thrust over the burn time
  (trapezoidal rule, with the interpolated end points included).
* **Average thrust** is total impulse divided by burn time.
* **Impulse class** doubles with each letter: A is 1.26-2.50 N·s, B up to
  5.00 N·s, ..., O up to 40 960 N·s. The common designation is the class
  letter followed by the rounded average thrust, e.g. ``H130``.
* **Specific impulse** (when the propellant mass is known) is
  I_sp = I_t / (m_p g0).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .ballistics import G0
from .capture import TestRecord

THRESHOLD = 0.05
CLASS_LETTERS = "ABCDEFGHIJKLMNO"


@dataclass(frozen=True, slots=True)
class MotorClass:
    """Impulse class of a total impulse value."""

    letter: str  #: e.g. "H", or "1/2A", "1/4A" for very small motors
    lower: float  #: N·s, exclusive
    upper: float  #: N·s, inclusive
    fraction: float  #: position within the class, 0..1 (e.g. 0.07 = 7 % H)

    @property
    def percent(self) -> float:
        return 100.0 * self.fraction


def impulse_class(total_impulse: float) -> MotorClass:
    """Classify a total impulse in N·s (NAR / NFPA 1125 letter classes)."""
    if total_impulse <= 0:
        raise ValueError("total impulse must be positive")
    if total_impulse <= 0.625:
        return MotorClass("1/4A", 0.0, 0.625, total_impulse / 0.625)
    if total_impulse <= 1.25:
        return MotorClass("1/2A", 0.625, 1.25, (total_impulse - 0.625) / 0.625)
    n = max(0, math.ceil(math.log2(total_impulse / 2.5) - 1e-12))
    if n >= len(CLASS_LETTERS):
        raise ValueError(f"{total_impulse:.0f} N·s is beyond the O class")
    upper = 2.5 * 2.0**n
    lower = upper / 2.0
    return MotorClass(CLASS_LETTERS[n], lower, upper, (total_impulse - lower) / (upper - lower))


@dataclass(frozen=True, slots=True)
class BurnReport:
    """Reduced results of one static fire."""

    total_impulse: float  #: N·s
    burn_time: float  #: s
    average_thrust: float  #: N
    peak_thrust: float  #: N
    time_to_peak: float  #: s from burn start
    t_start: float  #: s, record time
    t_end: float  #: s, record time
    baseline: float  #: N removed from the raw calibrated thrust
    noise_rms: float  #: N, pre-fire noise floor
    motor_class: MotorClass
    ignition_delay: float | None  #: s from relay close to burn start
    peak_temp: float | None  #: deg C
    specific_impulse: float | None  #: s

    @property
    def designation(self) -> str:
        return f"{self.motor_class.letter}{round(self.average_thrust)}"


def _crossing(t0: float, f0: float, t1: float, f1: float, level: float) -> float:
    if f1 == f0:
        return t0
    return t0 + (level - f0) * (t1 - t0) / (f1 - f0)


def burn_window(
    t: np.ndarray, f: np.ndarray, threshold: float = THRESHOLD
) -> tuple[float, float, int, int]:
    """Return ``(t_start, t_end, i_first, i_last)`` of the burn.

    ``i_first..i_last`` are the sample indices strictly inside the window.
    """
    peak_i = int(np.argmax(f))
    level = threshold * f[peak_i]
    above = f >= level
    i = peak_i
    while i > 0 and above[i - 1]:
        i -= 1
    j = peak_i
    while j < len(f) - 1 and above[j + 1]:
        j += 1
    t_start = _crossing(t[i - 1], f[i - 1], t[i], f[i], level) if i > 0 else float(t[0])
    t_end = _crossing(t[j], f[j], t[j + 1], f[j + 1], level) if j < len(f) - 1 else float(t[-1])
    return float(t_start), float(t_end), i, j


def integrate_window(t: np.ndarray, f: np.ndarray, t_start: float, t_end: float) -> float:
    """Trapezoidal integral of ``f`` over [t_start, t_end], interpolating the ends."""
    inside = (t > t_start) & (t < t_end)
    ts = np.concatenate(([t_start], t[inside], [t_end]))
    fs = np.concatenate(([np.interp(t_start, t, f)], f[inside], [np.interp(t_end, t, f)]))
    return float(np.trapezoid(fs, ts))


def analyze(
    record: TestRecord,
    propellant_mass: float | None = None,
    threshold: float = THRESHOLD,
) -> BurnReport:
    """Reduce a static-fire record to a :class:`BurnReport`.

    The baseline (residual tare) is the median thrust over the quiet period
    before the relay closes, or over the first 10 % of the record if the
    capture has no relay information.
    """
    t, f_cal = record.t, record.thrust
    if len(t) < 8:
        raise ValueError("record is too short to analyse")
    fire_t = record.fire_time()
    quiet = t < fire_t if fire_t is not None else t < t[0] + 0.1 * (t[-1] - t[0])
    if quiet.sum() < 4:
        quiet = np.zeros_like(t, dtype=bool)
        quiet[: max(4, len(t) // 20)] = True
    baseline = float(np.median(f_cal[quiet]))
    noise = float(np.std(f_cal[quiet]))
    f = f_cal - baseline
    peak = float(f.max())
    if peak < max(10 * noise, 1e-9):
        raise ValueError(
            f"no burn found: peak {peak:.2f} N is within the noise floor ({noise:.2f} N rms)"
        )
    t_start, t_end, _, _ = burn_window(t, f, threshold)
    impulse = integrate_window(t, f, t_start, t_end)
    burn_time = t_end - t_start
    temps = record.temp[np.isfinite(record.temp)]
    isp = impulse / (propellant_mass * G0) if propellant_mass else None
    return BurnReport(
        total_impulse=impulse,
        burn_time=burn_time,
        average_thrust=impulse / burn_time,
        peak_thrust=peak,
        time_to_peak=float(t[int(np.argmax(f))]) - t_start,
        t_start=t_start,
        t_end=t_end,
        baseline=baseline,
        noise_rms=noise,
        motor_class=impulse_class(impulse),
        ignition_delay=(t_start - fire_t) if fire_t is not None else None,
        peak_temp=float(temps.max()) if temps.size else None,
        specific_impulse=isp,
    )

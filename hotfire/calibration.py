"""Two-point load-cell calibration, and the wizard that runs it on a stand.

A strain-gauge load cell into an HX711 is linear to well under 0.1 % of
full scale, so two points fix it: the empty stand gives the zero offset, a
known mass gives the slope::

    counts_per_newton = (c_loaded - c_empty) / (m g)
    zero_offset       = c_empty

with ``g = 9.80665 m/s²`` (standard gravity, as in the motor-class tables;
local gravity differs by up to 0.3 %, small next to a typical 1 % reference
mass). Averaging ``n`` samples cuts the HX711's conversion noise by √n,
so a three-second capture at 80 SPS (240 samples) pins each point to about
1/15 of the single-sample noise.

The result is sent to the board in a CALIBRATE frame; the board validates
it, stores it in flash (NVS) and answers with a HELLO carrying the new
values, which the wizard checks bit-for-bit.
"""

from __future__ import annotations

import math
import struct
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from . import protocol as proto
from .ballistics import G0
from .interlock import Reason, State
from .link import Link

MIN_SAMPLES = 10


@dataclass(frozen=True, slots=True)
class Reading:
    """Mean and spread of a batch of raw HX711 counts."""

    mean: float
    std: float
    n: int

    @property
    def stderr(self) -> float:
        """Standard error of the mean, in counts."""
        return self.std / math.sqrt(self.n)


def reading(counts: Sequence[int] | np.ndarray) -> Reading:
    """Summarise raw counts; needs at least ``MIN_SAMPLES``."""
    arr = np.asarray(counts, dtype=float)
    if arr.size < MIN_SAMPLES:
        raise ValueError(
            f"only {arr.size} samples arrived (need {MIN_SAMPLES}); is the stand streaming?"
        )
    return Reading(float(arr.mean()), float(arr.std(ddof=1)), int(arr.size))


@dataclass(frozen=True, slots=True)
class TwoPoint:
    """A load-cell calibration and how good it is."""

    counts_per_newton: float
    zero_offset: int
    load_n: float  #: weight of the reference mass
    resolution_n: float  #: one count, in newtons
    noise_n: float  #: single-sample noise (1 sigma), in newtons
    slope_uncertainty: float  #: relative, from the two means' standard errors

    def thrust(self, raw: float) -> float:
        return (raw - self.zero_offset) / self.counts_per_newton


def two_point(empty: Reading, loaded: Reading, mass_kg: float, g: float = G0) -> TwoPoint:
    """Calibration from an empty reading and one with ``mass_kg`` hanging."""
    if not (mass_kg > 0 and math.isfinite(mass_kg)):
        raise ValueError("the reference mass must be a positive number of kilograms")
    delta = loaded.mean - empty.mean
    noise = max(empty.std, loaded.std, 1.0)
    if abs(delta) < 10 * noise:
        raise ValueError(
            f"the reading only moved {delta:+.0f} counts (noise {noise:.0f}). "
            "Is the mass hanging from the load cell, and is the cell wired to E+/E-/A+/A-?"
        )
    load_n = mass_kg * g
    cpn = delta / load_n
    if not 1.0 <= abs(cpn) <= 1e6:
        raise ValueError(f"{cpn:.3g} counts/N is outside what an HX711 load cell can produce")
    zero = round(empty.mean)
    if not -(1 << 23) < zero < (1 << 23):
        raise ValueError("the empty reading is at the edge of the ADC range; check the wiring")
    rel = math.hypot(empty.stderr, loaded.stderr) / abs(delta)
    return TwoPoint(cpn, zero, load_n, 1.0 / abs(cpn), empty.std / abs(cpn), rel)


def collect(
    link: Link,
    seconds: float,
    clock: Callable[[], float] = time.monotonic,
) -> Reading:
    """Average the raw load-cell counts the stand sends for ``seconds``."""
    dec = proto.StreamDecoder()
    counts: list[int] = []
    end = clock() + seconds
    while clock() < end:
        for f in dec.feed(link.read(0.05)):
            if isinstance(f, proto.Sample):
                counts.append(f.load_raw)
    return reading(counts)


def _f32(x: float) -> float:
    return float(struct.unpack("<f", struct.pack("<f", x))[0])


def apply(
    link: Link,
    cal: TwoPoint,
    timeout: float = 2.0,
    clock: Callable[[], float] = time.monotonic,
) -> proto.Hello:
    """Send ``cal`` to the board and wait for its acknowledging HELLO."""
    want = (_f32(cal.counts_per_newton), cal.zero_offset)
    link.write(proto.encode(proto.Calibrate(1, 0, cal.counts_per_newton, cal.zero_offset)))
    dec = proto.StreamDecoder()
    end = clock() + timeout
    while clock() < end:
        for f in dec.feed(link.read(0.05)):
            if isinstance(f, proto.Hello) and (f.counts_per_newton, f.zero_offset) == want:
                return f
            if isinstance(f, proto.Event) and f.from_state == f.to_state:
                why = Reason(f.reason)
                if why == Reason.REFUSED_STATE:
                    raise RuntimeError(
                        f"the stand refused: it is {State(f.from_state).name}, "
                        "calibration needs SAFE"
                    )
                if why == Reason.REFUSED_VALUE:
                    raise RuntimeError("the stand refused the values as out of range")
    raise RuntimeError(
        "the stand did not confirm the calibration. Is it running Hotfire firmware v0.2+?"
    )


def run_wizard(
    link: Link,
    mass_kg: float,
    *,
    seconds: float = 3.0,
    ask: Callable[[str], str] = input,
    say: Callable[[str], None] = print,
    clock: Callable[[], float] = time.monotonic,
) -> TwoPoint | None:
    """Guide the operator through a two-point calibration. Returns None if cancelled."""
    say("  1/3  Remove everything from the thrust plate, then press Enter.")
    ask("       ")
    empty = collect(link, seconds, clock)
    say(f"       empty: {empty.mean:,.0f} counts, noise {empty.std:.0f} (n = {empty.n})")
    say(f"  2/3  Hang the {mass_kg:g} kg reference mass from the plate, let it settle,")
    say("       then press Enter.")
    ask("       ")
    loaded = collect(link, seconds, clock)
    say(f"       loaded: {loaded.mean:,.0f} counts, noise {loaded.std:.0f} (n = {loaded.n})")
    cal = two_point(empty, loaded, mass_kg)
    say("")
    say(f"       slope        {cal.counts_per_newton:,.2f} counts/N")
    say(f"       zero         {cal.zero_offset:,} counts")
    say(f"       resolution   {cal.resolution_n * 1000:.2f} mN per count")
    say(f"       noise        {cal.noise_n * 1000:.1f} mN rms per sample")
    say(f"       slope ±      {cal.slope_uncertainty * 100:.3f} % (from averaging)")
    say("")
    answer = ask("  3/3  Store this calibration on the stand? [Y/n] ").strip().lower()
    if answer not in ("", "y", "yes"):
        say("       Not stored.")
        return None
    apply(link, cal, clock=clock)
    say("       Stored in the stand's flash and confirmed.")
    return cal

"""An interactive simulated stand: the board on a virtual bench, driven by a host.

:class:`~hotfire.simulate.SimulatedStand` replays one scripted test. A
:class:`Bench` instead behaves like the real ESP32 sitting on a bench: it
answers whatever the host sends (ARM, FIRE, ABORT, TARE, CALIBRATE, heartbeats)
exactly as the firmware does, and exposes the *physical* things an operator
does with their hands:

* turn the arm **key** on or off,
* connect a fresh **igniter** (it burns open a few tens of ms after the relay closes),
* hang a static **load** on the thrust plate (a calibration mass),
* unplug the **thermocouple** (the stand locks out),
* **reload** a fresh motor after a firing.

Nothing fires unless the host keeps the heartbeat alive, so a dashboard or the
WebSocket bridge (:mod:`hotfire.serve`) is tested against the same rules as the
real board. :class:`LiveSimLink` streams a bench at wall-clock pace through the
ordinary :class:`~hotfire.link.Link` interface.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from . import protocol as proto
from .ballistics import Motor, knsb_38mm_2grain, simulate_burn
from .interlock import Cmd, Config, Inputs, Interlock, Reason, State
from .simulate import SensorConfig, StandPhysics

#: Matches the firmware's ``StandConfig`` defaults.
HELLO_PERIOD_MS = 1000
TARE_SAMPLES = 40
TC_FAULT_AFTER_MS = 300  #: three bad 10 Hz MAX31855 frames latch the fault


class BenchError(RuntimeError):
    """A physical action that a careful operator would not (or could not) do."""


def calibration_valid(counts_per_newton: float, zero_offset: int) -> bool:
    """The firmware's acceptance test for a CALIBRATE frame (``calibration.cpp``)."""
    mag = abs(counts_per_newton)
    if not (1.0 <= mag <= 1.0e6):  # NaN fails this too
        return False
    return -(1 << 23) < zero_offset < (1 << 23)


@dataclass(slots=True)
class BenchState:
    """What the operator can see and touch, as plain values (for status messages)."""

    key: bool
    igniter: bool
    motor_loaded: bool
    load_n: float
    tc_unplugged: bool
    state: str
    t_s: float

    def to_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "igniter": self.igniter,
            "motor_loaded": self.motor_loaded,
            "load_n": round(self.load_n, 3),
            "tc_unplugged": self.tc_unplugged,
            "state": self.state,
            "t_s": round(self.t_s, 3),
        }


@dataclass(slots=True)
class Bench:
    """A simulated board that obeys host commands. Advance it with :meth:`advance`."""

    motor: Motor = field(default_factory=knsb_38mm_2grain)
    sensors: SensorConfig = field(default_factory=SensorConfig)
    interlock_config: Config = field(default_factory=Config)
    seed: int = 7

    # Physical inputs (the operator's hands).
    key: bool = False
    igniter: bool = True
    load_n: float = 0.0
    tc_unplugged: bool = False

    # Device state.
    now_ms: int = 0
    counts_per_newton: float = field(init=False)
    zero_offset: int = field(init=False)
    motor_loaded: bool = field(init=False, default=True)
    _lock: Interlock = field(init=False)
    _phys: StandPhysics = field(init=False)
    _rx: proto.StreamDecoder = field(init=False)
    _pending: list[proto.Frame] = field(init=False)
    _out: list[bytes] = field(init=False)
    _seq: int = field(init=False, default=0)
    _next_hello_ms: int = field(init=False, default=HELLO_PERIOD_MS)
    _next_sample_us: int = field(init=False)
    _tare_left: int = field(init=False, default=0)
    _tare_sum: int = field(init=False, default=0)
    _relay_on_s: float = field(init=False, default=math.nan)
    _tc_bad_since_ms: int | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        sc = self.sensors
        self.counts_per_newton = sc.counts_per_newton  # factory calibration
        self.zero_offset = sc.zero_offset
        self._lock = Interlock(self.interlock_config)
        burn = simulate_burn(self.motor, dt=2e-4)
        self._phys = StandPhysics(burn, sc, np.random.default_rng(self.seed), 1e-3)
        self._rx = proto.StreamDecoder()
        self._pending = []
        self._out = []
        self._next_sample_us = round(1e6 / sc.sample_hz)
        self._hello()  # boot banner

    # ----------------------------------------------------------- read-outs

    @property
    def state(self) -> State:
        return self._lock.state

    @property
    def relay(self) -> bool:
        return self._lock.relay and self.key

    @property
    def tc_fault(self) -> bool:
        return (
            self._tc_bad_since_ms is not None
            and self.now_ms - self._tc_bad_since_ms >= TC_FAULT_AFTER_MS
        )

    @property
    def continuity(self) -> bool:
        return self.igniter

    @property
    def burning(self) -> bool:
        return self._phys.burning(self.now_ms / 1000)

    def snapshot(self) -> BenchState:
        return BenchState(
            self.key,
            self.igniter,
            self.motor_loaded,
            self.load_n,
            self.tc_unplugged,
            self.state.name,
            self.now_ms / 1000,
        )

    # ------------------------------------------------------ operator hands

    def set_key(self, on: bool) -> None:
        self.key = bool(on)

    def set_igniter(self, connected: bool) -> None:
        """Connect a fresh igniter (or pull it). Refused while the stand is live."""
        if connected and self.state != State.SAFE:
            raise BenchError("connect igniters only with the stand SAFE")
        self.igniter = bool(connected)

    def set_load(self, newtons: float) -> None:
        if not math.isfinite(newtons) or abs(newtons) > 5000:
            raise BenchError("static load must be a finite number of newtons, |F| <= 5 kN")
        self.load_n = float(newtons)

    def set_thermocouple(self, plugged: bool) -> None:
        self.tc_unplugged = not plugged

    def reload(self) -> None:
        """Bolt in a fresh motor. Range rule: key off and stand SAFE first."""
        if self.key:
            raise BenchError("turn the arm key off before approaching the stand")
        if self.state != State.SAFE or self.burning:
            raise BenchError("wait until the stand is SAFE and the motor has burned out")
        self._phys.ignition_s = math.nan  # same case, still warm; a new grain
        self.motor_loaded = True

    # ------------------------------------------------------ host interface

    def receive(self, data: bytes) -> None:
        """Bytes from the host (COBS frames). Acted on at the next tick, like the UART."""
        for f in self._rx.feed(data):
            if isinstance(f, proto.Command | proto.Calibrate):
                self._pending.append(f)

    def advance(self, to_ms: int) -> bytes:
        """Run 1 ms ticks up to ``to_ms`` and return every byte the board sent."""
        while self.now_ms < to_ms:
            self.now_ms += 1
            self._tick()
        out = b"".join(self._out)
        self._out.clear()
        return out

    # ------------------------------------------------------------- device

    def _send(self, frame: proto.Frame) -> None:
        self._out.append(proto.encode(frame))

    def _next_seq(self) -> int:
        self._seq = (self._seq + 1) & 0xFFFF
        return self._seq

    def _hello(self) -> None:
        self._send(
            proto.Hello(
                self._next_seq(),
                (self.now_ms * 1000) & 0xFFFFFFFF,
                proto.PROTOCOL_VERSION,
                self.sensors.sample_hz,
                self.counts_per_newton,
                self.zero_offset,
            )
        )

    def _event(self, src: State, dst: State, reason: Reason) -> None:
        t_us = (self.now_ms * 1000) & 0xFFFFFFFF
        self._send(proto.Event(self._next_seq(), t_us, int(src), int(dst), int(reason)))

    def _step_lock(self, cmd: Cmd) -> None:
        t_s = self.now_ms / 1000
        inp = Inputs(self.now_ms, self.key, self.continuity, self.tc_fault, cmd)
        for tr in self._lock.step(inp):
            self._event(tr.src, tr.dst, tr.reason)
            if tr.dst == State.FIRING:
                self._relay_on_s = t_s
                if self.igniter and self.motor_loaded:
                    self._phys.ignite(t_s)
                    self.motor_loaded = False

    def _handle(self, frame: proto.Frame) -> bool:
        """Act on one host frame; True if it counted as a command (heartbeat)."""
        if isinstance(frame, proto.Calibrate):
            if self.state != State.SAFE:
                self._event(self.state, self.state, Reason.REFUSED_STATE)
            elif not calibration_valid(frame.counts_per_newton, frame.zero_offset):
                self._event(self.state, self.state, Reason.REFUSED_VALUE)
            else:
                self.counts_per_newton = frame.counts_per_newton
                self.zero_offset = frame.zero_offset
                self._tare_left = 0
                self._hello()
            return False
        assert isinstance(frame, proto.Command)
        if not 1 <= frame.command <= 6:
            return False
        cmd = Cmd(frame.command)
        if cmd == Cmd.TARE:
            if self.state != State.SAFE:
                self._event(self.state, self.state, Reason.REFUSED_STATE)
            elif self._tare_left == 0:
                self._tare_left, self._tare_sum = TARE_SAMPLES, 0
        self._step_lock(cmd)
        return True

    def _tick(self) -> None:
        t_ms = self.now_ms
        t_s = t_ms / 1000
        # The igniter burns open shortly after the relay closes.
        if (
            not math.isnan(self._relay_on_s)
            and self.igniter
            and t_s >= self._relay_on_s + self.sensors.continuity_open_s
        ):
            self.igniter = False
        if self.tc_unplugged:
            if self._tc_bad_since_ms is None:
                self._tc_bad_since_ms = t_ms
        else:
            self._tc_bad_since_ms = None
        self._phys.tc_fault = self.tc_unplugged

        commanded = False
        pending, self._pending = self._pending, []
        for f in pending:
            commanded = self._handle(f) or commanded
        if not commanded:
            self._step_lock(Cmd.NONE)
        if self.state != State.FIRING:
            self._relay_on_s = math.nan

        thrust = self._phys.step(t_s)
        while self._next_sample_us <= t_ms * 1000:
            raw = self._phys.load_raw(thrust, self.load_n)
            if self._tare_left > 0:
                self._tare_sum += raw
                self._tare_left -= 1
                if self._tare_left == 0:
                    n = TARE_SAMPLES
                    half = n // 2 if self._tare_sum >= 0 else -(n // 2)
                    self.zero_offset = int((self._tare_sum + half) / n)
                    self._hello()
            self._send(
                proto.Sample(
                    self._next_seq(),
                    self._next_sample_us & 0xFFFFFFFF,
                    raw,
                    self._phys.temp_q,
                    int(self.state),
                    self._flags(),
                )
            )
            self._next_sample_us += round(1e6 / self.sensors.sample_hz)

        if t_ms >= self._next_hello_ms:
            self._hello()
            self._next_hello_ms += HELLO_PERIOD_MS

    def _flags(self) -> proto.Flags:
        f = proto.Flags(0)
        if self.key:
            f |= proto.Flags.KEY
        if self.continuity:
            f |= proto.Flags.CONTINUITY
        if self.relay:
            f |= proto.Flags.RELAY
        if self.tc_fault:
            f |= proto.Flags.TC_FAULT
        if self._lock.heartbeat_ok(self.now_ms):
            f |= proto.Flags.HEARTBEAT
        return f


class LiveSimLink:
    """A :class:`Bench` streamed at ``speed`` times wall-clock time, as a Link.

    Unlike :class:`~hotfire.link.SimLink`, commands written to it are obeyed,
    so ``hotfire calibrate --sim`` and ``hotfire serve --sim`` behave like a
    real board.
    """

    def __init__(
        self,
        bench: Bench | None = None,
        speed: float = 1.0,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if speed <= 0:
            raise ValueError("an interactive stand needs speed > 0")
        self.bench = bench or Bench()
        self.speed = speed
        self.name = f"interactive simulated stand ({self.bench.motor.name})"
        self.reconnects = 0
        self._clock = clock
        self._sleep = sleep
        self._t0 = clock()
        self._closed = False
        self._buf = bytearray()

    def _sim_ms(self) -> int:
        return int((self._clock() - self._t0) * self.speed * 1000)

    def read(self, timeout: float) -> bytes:
        if self._closed:
            self._sleep(min(timeout, 0.05))
            return b""
        self._buf += self.bench.advance(self._sim_ms())
        if not self._buf:
            # Nothing yet: wait for the next conversion (12.5 ms at 80 SPS), not the full timeout.
            self._sleep(min(timeout, 0.004))
            self._buf += self.bench.advance(self._sim_ms())
        out = bytes(self._buf)
        self._buf.clear()
        return out

    def write(self, data: bytes) -> bool:
        if self._closed:
            return False
        self._buf += self.bench.advance(self._sim_ms())  # commands land at the current instant
        self.bench.receive(data)
        return True

    def close(self) -> None:
        self._closed = True

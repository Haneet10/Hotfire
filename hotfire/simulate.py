"""Hardware-free test stand: a byte-exact stand-in for the ESP32 on the bench.

:class:`SimulatedStand` runs the *same* interlock state machine the firmware
runs, feeds it a scripted host session (heartbeats, ARM, FIRE), lights the
simulated motor from :mod:`hotfire.ballistics` when the relay closes, and
emits the frames the real board would emit, through realistic sensor models:

* **Load cell + HX711.** 24-bit counts with a preload offset, the
  calibration slope of a 1 kN, 2 mV/V cell at gain 128 (about 4300
  counts/N), ~40 counts of conversion noise and ~1.5 % combustion roughness
  on top of the thrust. Converted at the HX711's 80 SPS.
* **K-type thermocouple + MAX31855** on the case exterior: a two-node
  lumped thermal model (hot liner wall coupled to the outer case), quarter
  degree quantisation, refreshed at the chip's ~10 Hz.
* **Igniter continuity** opens a few tens of milliseconds after the relay
  closes, as a real e-match does when it burns through.

Everything downstream (decoder, CSV, analysis, the web dashboard) cannot tell
the difference, which is the point: the whole pipeline is testable in CI.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass, field

import numpy as np

from . import protocol as proto
from .ballistics import BurnResult, Motor, knsb_38mm_2grain, simulate_burn
from .interlock import Cmd, Config, Inputs, Interlock, State


@dataclass(frozen=True, slots=True)
class SensorConfig:
    """Sensor and calibration parameters of the simulated stand."""

    sample_hz: int = 80
    counts_per_newton: float = 4302.0
    zero_offset: int = 84_210  #: counts with the empty thrust plate mounted
    adc_noise_counts: float = 40.0
    roughness: float = 0.015  #: rms combustion roughness, fraction of thrust
    ambient_c: float = 18.0
    tc_hz: float = 10.0
    ignition_delay_s: float = 0.22  #: relay close to first pressure rise
    continuity_open_s: float = 0.04  #: relay close to e-match burning open


@dataclass(frozen=True, slots=True)
class HostScript:
    """What the operator does, in seconds from boot."""

    key_on_s: float = 1.0
    arm_s: float = 2.0
    fire_s: float = 3.0
    heartbeat_period_s: float = 0.2
    post_burn_s: float = 6.0  #: keep recording after burnout
    key_off_after_s: float = 1.0  #: key back off this long after the fire pulse


@dataclass(slots=True)
class Truth:
    """Ground truth kept alongside the wire stream, for tests and plots."""

    burn: BurnResult
    ignition_s: float = math.nan
    fire_s: float = math.nan


@dataclass(slots=True)
class SimulatedStand:
    """Scripted, deterministic simulation of one static fire."""

    motor: Motor = field(default_factory=knsb_38mm_2grain)
    sensors: SensorConfig = field(default_factory=SensorConfig)
    script: HostScript = field(default_factory=HostScript)
    interlock_config: Config = field(default_factory=Config)
    seed: int = 7
    tick_ms: int = 1

    def frames(self) -> Iterator[tuple[float, proto.Frame]]:
        """Yield ``(t_seconds, frame)`` in transmission order."""
        burn = simulate_burn(self.motor, dt=2e-4)
        yield from self._run(burn, Truth(burn))

    def run(self) -> tuple[bytes, Truth]:
        """Simulate the whole test; return the raw serial capture and the truth."""
        burn = simulate_burn(self.motor, dt=2e-4)
        truth = Truth(burn)
        wire = b"".join(proto.encode(f) for _, f in self._run(burn, truth))
        return wire, truth

    # ------------------------------------------------------------------ core

    def _run(self, burn: BurnResult, truth: Truth) -> Iterator[tuple[float, proto.Frame]]:
        sc, hs = self.sensors, self.script
        rng = np.random.default_rng(self.seed)
        lock = Interlock(self.interlock_config)
        seq = 0

        def next_seq() -> int:
            nonlocal seq
            seq = (seq + 1) & 0xFFFF
            return seq

        def hello(t_us: int) -> proto.Hello:
            return proto.Hello(
                next_seq(),
                t_us,
                proto.PROTOCOL_VERSION,
                sc.sample_hz,
                sc.counts_per_newton,
                sc.zero_offset,
            )

        # HELLO on boot and once a second, so a host that connects late (or
        # loses a frame) still learns the calibration.
        yield 0.0, hello(0)
        next_hello_ms = 1000

        burn_t, burn_f, burn_p = burn.t, burn.thrust, burn.pressure
        burn_len = float(burn_t[-1])
        sample_period_us = round(1e6 / sc.sample_hz)
        next_sample_us = sample_period_us
        tc_period_s = 1.0 / sc.tc_hz
        next_tc_s = 0.0
        temp_q = round(sc.ambient_c * 4)
        wall_c = case_c = sc.ambient_c
        rough = 0.0
        relay_on_s = math.nan
        ignition_s = math.nan
        fire_end_s = math.nan
        end_s = hs.fire_s + self.interlock_config.countdown_ms / 1000 + 30.0
        cmds = self._command_schedule()
        cmd_i = 0
        dt = self.tick_ms / 1000.0

        t_ms = 0
        while True:
            t_s = t_ms / 1000.0
            if t_s > end_s:
                break
            # --- host side ------------------------------------------------
            cmd = Cmd.NONE
            while cmd_i < len(cmds) and cmds[cmd_i][0] <= t_ms:
                # Real commands outrank the heartbeat scheduled on the same tick.
                if cmd == Cmd.NONE or cmd == Cmd.HEARTBEAT:
                    cmd = cmds[cmd_i][1]
                cmd_i += 1
            key_off_s = fire_end_s + hs.key_off_after_s if not math.isnan(fire_end_s) else math.inf
            key = hs.key_on_s <= t_s < key_off_s
            continuity = math.isnan(relay_on_s) or t_s < relay_on_s + sc.continuity_open_s

            # --- device side ----------------------------------------------
            for tr in lock.step(Inputs(t_ms, key, continuity, False, cmd)):
                yield t_s, proto.Event(next_seq(), t_ms * 1000, tr.src, tr.dst, tr.reason)
                if tr.dst == State.FIRING:
                    relay_on_s = t_s
                    ignition_s = t_s + sc.ignition_delay_s
                    truth.fire_s, truth.ignition_s = t_s, ignition_s
                if tr.src == State.FIRING:
                    fire_end_s = t_s

            if t_ms >= next_hello_ms:
                yield t_s, hello(t_ms * 1000)
                next_hello_ms += 1000

            # --- physics --------------------------------------------------
            tb = t_s - ignition_s if not math.isnan(ignition_s) else -1.0
            burning = 0.0 <= tb <= burn_len
            thrust = float(np.interp(tb, burn_t, burn_f)) if burning else 0.0
            pc_mpa = float(np.interp(tb, burn_t, burn_p)) / 1e6 if burning else 0.0
            # Two-node case heating: liner wall heated by the gas, case lags it.
            wall_c += dt * (25.0 * max(pc_mpa - 0.1, 0.0) - (wall_c - case_c) / 2.5)
            case_c += dt * ((wall_c - case_c) / 2.5 - (case_c - sc.ambient_c) / 120.0)

            if t_s >= next_tc_s:
                temp_q = round((case_c + rng.normal(0.0, 0.12)) * 4)
                next_tc_s += tc_period_s

            while next_sample_us <= t_ms * 1000:
                alpha = 0.35  # first-order shaping of the roughness noise
                rough = (1 - alpha) * rough + alpha * rng.normal(0.0, 1.0)
                force = thrust * (1.0 + sc.roughness * rough * 1.8)
                raw = sc.zero_offset + force * sc.counts_per_newton
                raw += rng.normal(0.0, sc.adc_noise_counts)
                raw_i = int(np.clip(round(raw), -(1 << 23), (1 << 23) - 1))
                flags = proto.Flags(0)
                if key:
                    flags |= proto.Flags.KEY
                if continuity:
                    flags |= proto.Flags.CONTINUITY
                if lock.relay:
                    flags |= proto.Flags.RELAY
                if lock.heartbeat_ok(t_ms):
                    flags |= proto.Flags.HEARTBEAT
                yield (
                    next_sample_us / 1e6,
                    proto.Sample(next_seq(), next_sample_us, raw_i, temp_q, int(lock.state), flags),
                )
                next_sample_us += sample_period_us

            if not math.isnan(ignition_s) and t_s > ignition_s + burn_len + hs.post_burn_s:
                break
            t_ms += self.tick_ms

    def _command_schedule(self) -> list[tuple[int, Cmd]]:
        hs = self.script
        events: list[tuple[int, int, Cmd]] = []
        t = 0.5
        while t < 120.0:
            events.append((round(t * 1000), 1, Cmd.HEARTBEAT))
            t += hs.heartbeat_period_s
        events.append((round(hs.arm_s * 1000), 0, Cmd.ARM))
        events.append((round(hs.fire_s * 1000), 0, Cmd.FIRE))
        events.sort(key=lambda e: (e[0], e[1]))
        return [(t_ms, c) for t_ms, _, c in events]

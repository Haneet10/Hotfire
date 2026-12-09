"""Ignition safety interlock: the state machine that decides when the relay closes.

This is the *reference model*. The firmware runs a line-for-line C++ port
(``firmware/lib/hotfire_core/src/interlock.cpp``) and both are driven through
the same scripted scenarios in ``tests/golden/interlock.txt``, so a change to
one that is not mirrored in the other fails CI.

Design rules, from common amateur and university test-stand practice
(e.g. NFPA 1127 launch-control requirements, Tripoli/NAR range safety codes):

* **Two independent permissives.** Arming needs the physical key switch AND a
  host ARM command AND a closed igniter continuity loop AND no sensor fault
  AND a fresh host heartbeat. Software alone can never arm the stand.
* **The relay is energised only in FIRING**, and only for a fixed pulse.
* **Fail safe.** Key off, ABORT, heartbeat loss, loss of continuity while
  armed, arm timeout or a sensor fault drop the stand back to SAFE (or
  LOCKOUT) immediately; nothing is retried automatically.
* **No re-fire without a key cycle.** After any return to SAFE (a firing,
  an abort, a disarm) or a lockout, the key must be seen OFF before the
  stand can be armed again.

The machine is a pure function of its inputs and the clock, so it can be
tested exhaustively without hardware.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum


class State(IntEnum):
    """Interlock states. Values are part of the wire protocol."""

    SAFE = 0
    ARMED = 1
    COUNTDOWN = 2
    FIRING = 3
    LOCKOUT = 4


class Cmd(IntEnum):
    """Host commands. Values are part of the wire protocol."""

    NONE = 0
    ARM = 1
    DISARM = 2
    FIRE = 3
    ABORT = 4
    TARE = 5
    HEARTBEAT = 6


class Reason(IntEnum):
    """Why a transition (or refusal) happened. Values are part of the protocol."""

    NONE = 0
    ARMED_OK = 1
    DISARM_CMD = 2
    ABORT_CMD = 3
    KEY_OFF = 4
    CONTINUITY_LOST = 5
    HEARTBEAT_LOST = 6
    ARM_TIMEOUT = 7
    COUNTDOWN_DONE = 8
    FIRE_COMPLETE = 9
    SENSOR_FAULT = 10
    FAULT_CLEARED = 11
    REFUSED_KEY = 12
    REFUSED_CONTINUITY = 13
    REFUSED_FAULT = 14
    REFUSED_KEY_CYCLE = 15
    REFUSED_STATE = 16
    FIRE_CMD = 17
    REFUSED_VALUE = 18  #: CALIBRATE with an impossible slope or offset (device only)


@dataclass(frozen=True, slots=True)
class Config:
    """Timing parameters, in milliseconds."""

    heartbeat_timeout_ms: int = 500
    countdown_ms: int = 3000
    fire_pulse_ms: int = 1500
    arm_timeout_ms: int = 60_000


@dataclass(frozen=True, slots=True)
class Inputs:
    """Everything the interlock reads on one tick."""

    now_ms: int
    key: bool
    continuity: bool
    fault: bool = False
    cmd: Cmd = Cmd.NONE


@dataclass(frozen=True, slots=True)
class Transition:
    """A state change, or a refused request when ``src == dst``."""

    src: State
    dst: State
    reason: Reason


@dataclass(slots=True)
class Interlock:
    """The ignition interlock. Call :meth:`step` on every control tick."""

    config: Config = field(default_factory=Config)
    state: State = State.SAFE
    entered_ms: int = 0
    last_heartbeat_ms: int | None = None
    key_cycle_required: bool = False

    @property
    def relay(self) -> bool:
        """True only while firing: the single output that can light a motor."""
        return self.state == State.FIRING

    def heartbeat_ok(self, now_ms: int) -> bool:
        """Whether a host command arrived within the heartbeat timeout."""
        return (
            self.last_heartbeat_ms is not None
            and now_ms - self.last_heartbeat_ms <= self.config.heartbeat_timeout_ms
        )

    def _go(self, dst: State, reason: Reason, now_ms: int) -> Transition:
        src = self.state
        self.state = dst
        self.entered_ms = now_ms
        if dst in (State.SAFE, State.LOCKOUT) and src != State.SAFE:
            self.key_cycle_required = True
        return Transition(src, dst, reason)

    def _refuse(self, reason: Reason) -> Transition:
        return Transition(self.state, self.state, reason)

    def step(self, inp: Inputs) -> list[Transition]:
        """Advance one tick and return the transitions that happened.

        Order of evaluation matters and is identical in the firmware:
        heartbeat bookkeeping, key-cycle latch, faults, global aborts,
        then the per-state logic.
        """
        now = inp.now_ms
        cfg = self.config
        out: list[Transition] = []
        if inp.cmd != Cmd.NONE:
            self.last_heartbeat_ms = now
        if not inp.key:
            self.key_cycle_required = False

        # 1. Sensor faults lock the stand out from any state.
        if inp.fault and self.state != State.LOCKOUT:
            out.append(self._go(State.LOCKOUT, Reason.SENSOR_FAULT, now))
            return out
        if self.state == State.LOCKOUT:
            if not inp.fault and not inp.key:
                out.append(self._go(State.SAFE, Reason.FAULT_CLEARED, now))
                self.key_cycle_required = False
            return out

        live = self.state in (State.ARMED, State.COUNTDOWN, State.FIRING)
        # 2. Global aborts (apply to ARMED, COUNTDOWN and FIRING).
        if live:
            if inp.cmd == Cmd.ABORT:
                out.append(self._go(State.SAFE, Reason.ABORT_CMD, now))
                return out
            if not inp.key:
                out.append(self._go(State.SAFE, Reason.KEY_OFF, now))
                return out
        # 3. Per-state logic.
        if self.state == State.SAFE:
            if inp.cmd == Cmd.ARM:
                refusal = self._arm_refusal(inp)
                if refusal is None:
                    out.append(self._go(State.ARMED, Reason.ARMED_OK, now))
                else:
                    out.append(self._refuse(refusal))
            elif inp.cmd == Cmd.FIRE:
                out.append(self._refuse(Reason.REFUSED_STATE))
        elif self.state == State.ARMED:
            if inp.cmd == Cmd.DISARM:
                out.append(self._go(State.SAFE, Reason.DISARM_CMD, now))
            elif not inp.continuity:
                out.append(self._go(State.SAFE, Reason.CONTINUITY_LOST, now))
            elif not self.heartbeat_ok(now):
                out.append(self._go(State.SAFE, Reason.HEARTBEAT_LOST, now))
            elif now - self.entered_ms >= cfg.arm_timeout_ms:
                out.append(self._go(State.SAFE, Reason.ARM_TIMEOUT, now))
            elif inp.cmd == Cmd.FIRE:
                out.append(self._go(State.COUNTDOWN, Reason.FIRE_CMD, now))
        elif self.state == State.COUNTDOWN:
            if inp.cmd == Cmd.DISARM:
                out.append(self._go(State.SAFE, Reason.DISARM_CMD, now))
            elif not inp.continuity:
                out.append(self._go(State.SAFE, Reason.CONTINUITY_LOST, now))
            elif not self.heartbeat_ok(now):
                out.append(self._go(State.SAFE, Reason.HEARTBEAT_LOST, now))
            elif now - self.entered_ms >= cfg.countdown_ms:
                out.append(self._go(State.FIRING, Reason.COUNTDOWN_DONE, now))
        elif self.state == State.FIRING:  # noqa: SIM102 (mirrors the C++ port)
            # Continuity is expected to open as the igniter burns, and the
            # heartbeat no longer matters: the pulse ends on its own.
            if now - self.entered_ms >= cfg.fire_pulse_ms:
                out.append(self._go(State.SAFE, Reason.FIRE_COMPLETE, now))
        return out

    def _arm_refusal(self, inp: Inputs) -> Reason | None:
        if not inp.key:
            return Reason.REFUSED_KEY
        if self.key_cycle_required:
            return Reason.REFUSED_KEY_CYCLE
        if not inp.continuity:
            return Reason.REFUSED_CONTINUITY
        return None  # the ARM command itself refreshes the heartbeat

"""Ignition interlock: permissives, aborts, timeouts and safety invariants."""

import random

from hotfire.interlock import Cmd, Config, Inputs, Interlock, Reason, State


def armed(t: int = 0) -> Interlock:
    lock = Interlock()
    lock.step(Inputs(t, True, True, False, Cmd.ARM))
    assert lock.state == State.ARMED
    return lock


def test_full_sequence_fires_once_for_exact_pulse() -> None:
    cfg = Config()
    lock = armed()
    lock.step(Inputs(100, True, True, False, Cmd.FIRE))
    assert lock.state == State.COUNTDOWN and not lock.relay
    t = 100
    while lock.state == State.COUNTDOWN:
        t += 100
        lock.step(Inputs(t, True, True, False, Cmd.HEARTBEAT))
    assert lock.state == State.FIRING and lock.relay
    assert t == 100 + cfg.countdown_ms
    fired_at = t
    # Continuity opening and heartbeat loss while firing are expected: ignore.
    while lock.state == State.FIRING:
        t += 10
        lock.step(Inputs(t, True, False))
    assert t - fired_at == cfg.fire_pulse_ms
    assert lock.state == State.SAFE and not lock.relay


def test_arm_needs_key_and_continuity() -> None:
    lock = Interlock()
    (tr,) = lock.step(Inputs(0, False, True, False, Cmd.ARM))
    assert tr.reason == Reason.REFUSED_KEY and lock.state == State.SAFE
    (tr,) = lock.step(Inputs(10, True, False, False, Cmd.ARM))
    assert tr.reason == Reason.REFUSED_CONTINUITY and lock.state == State.SAFE


def test_fire_from_safe_is_refused() -> None:
    lock = Interlock()
    (tr,) = lock.step(Inputs(0, True, True, False, Cmd.FIRE))
    assert tr.src == tr.dst == State.SAFE and tr.reason == Reason.REFUSED_STATE


def test_heartbeat_loss_disarms() -> None:
    lock = armed()
    lock.step(Inputs(500, True, True))
    assert lock.state == State.ARMED
    (tr,) = lock.step(Inputs(501, True, True))
    assert tr.reason == Reason.HEARTBEAT_LOST and lock.state == State.SAFE


def test_heartbeat_loss_during_countdown_aborts() -> None:
    lock = armed()
    lock.step(Inputs(100, True, True, False, Cmd.FIRE))
    (tr,) = lock.step(Inputs(700, True, True))
    assert tr.reason == Reason.HEARTBEAT_LOST and lock.state == State.SAFE


def test_continuity_loss_while_armed() -> None:
    lock = armed()
    (tr,) = lock.step(Inputs(50, True, False))
    assert tr.reason == Reason.CONTINUITY_LOST


def test_key_off_aborts_firing() -> None:
    lock = armed()
    lock.step(Inputs(100, True, True, False, Cmd.FIRE))
    lock.step(Inputs(3100, True, True, False, Cmd.HEARTBEAT))
    assert lock.relay
    (tr,) = lock.step(Inputs(3200, False, True))
    assert tr.reason == Reason.KEY_OFF and not lock.relay


def test_abort_command_from_countdown() -> None:
    lock = armed()
    lock.step(Inputs(100, True, True, False, Cmd.FIRE))
    (tr,) = lock.step(Inputs(200, True, True, False, Cmd.ABORT))
    assert tr.reason == Reason.ABORT_CMD and lock.state == State.SAFE


def test_rearm_requires_key_cycle() -> None:
    lock = armed()
    lock.step(Inputs(100, True, True, False, Cmd.DISARM))
    (tr,) = lock.step(Inputs(200, True, True, False, Cmd.ARM))
    assert tr.reason == Reason.REFUSED_KEY_CYCLE
    lock.step(Inputs(300, False, True))
    (tr,) = lock.step(Inputs(400, True, True, False, Cmd.ARM))
    assert tr.reason == Reason.ARMED_OK


def test_arm_timeout() -> None:
    lock = armed()
    t = 0
    while lock.state == State.ARMED:
        t += 400
        lock.step(Inputs(t, True, True, False, Cmd.HEARTBEAT))
    assert t == Config().arm_timeout_ms
    assert lock.state == State.SAFE


def test_fault_locks_out_until_cleared_with_key_off() -> None:
    lock = armed()
    (tr,) = lock.step(Inputs(10, True, True, True, Cmd.HEARTBEAT))
    assert tr.reason == Reason.SENSOR_FAULT and lock.state == State.LOCKOUT
    assert lock.step(Inputs(20, True, True, False, Cmd.ARM)) == []  # key still on
    assert lock.state == State.LOCKOUT
    (tr,) = lock.step(Inputs(30, False, True))
    assert tr.reason == Reason.FAULT_CLEARED and lock.state == State.SAFE
    (tr,) = lock.step(Inputs(40, True, True, False, Cmd.ARM))
    assert tr.reason == Reason.ARMED_OK


def test_safety_invariants_under_random_inputs() -> None:
    """Relay closes only after key+ARM+FIRE+countdown, and never longer than the pulse."""
    cfg = Config()
    for seed in range(40):
        rng = random.Random(seed)
        lock = Interlock()
        t = 0
        relay_since: int | None = None
        for _ in range(3000):
            t += rng.choice((1, 10, 100, 300, 600))
            inp = Inputs(
                t,
                key=rng.random() < 0.85,
                continuity=rng.random() < 0.9,
                fault=rng.random() < 0.01,
                cmd=rng.choice(list(Cmd)) if rng.random() < 0.7 else Cmd.NONE,
            )
            prev = lock.state
            lock.step(inp)
            if lock.relay:
                assert inp.key and not inp.fault
                assert prev in (State.COUNTDOWN, State.FIRING)
                relay_since = t if relay_since is None else relay_since
                assert t - relay_since < cfg.fire_pulse_ms
            else:
                relay_since = None
            assert lock.relay == (lock.state == State.FIRING)

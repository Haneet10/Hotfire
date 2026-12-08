#include "interlock.h"

namespace hotfire {

bool Interlock::heartbeat_ok(uint32_t now_ms) const {
  // Unsigned subtraction is wrap-safe across the 49.7-day millis() rollover.
  return have_heartbeat_ && now_ms - last_heartbeat_ms_ <= cfg_.heartbeat_timeout_ms;
}

int Interlock::go(State dst, Reason reason, uint32_t now_ms, Transition* out) {
  State src = state_;
  state_ = dst;
  entered_ms_ = now_ms;
  if ((dst == State::Safe || dst == State::Lockout) && src != State::Safe) {
    key_cycle_required_ = true;
  }
  *out = Transition{src, dst, reason};
  return 1;
}

int Interlock::refuse(Reason reason, Transition* out) {
  *out = Transition{state_, state_, reason};
  return 1;
}

int Interlock::step(const InterlockInputs& in, Transition* out) {
  const uint32_t now = in.now_ms;
  if (in.cmd != Cmd::None) {
    last_heartbeat_ms_ = now;
    have_heartbeat_ = true;
  }
  if (!in.key) key_cycle_required_ = false;

  // 1. Sensor faults lock the stand out from any state.
  if (in.fault && state_ != State::Lockout) return go(State::Lockout, Reason::SensorFault, now, out);
  if (state_ == State::Lockout) {
    if (!in.fault && !in.key) {
      int n = go(State::Safe, Reason::FaultCleared, now, out);
      key_cycle_required_ = false;
      return n;
    }
    return 0;
  }

  const bool live = state_ == State::Armed || state_ == State::Countdown || state_ == State::Firing;
  // 2. Global aborts.
  if (live) {
    if (in.cmd == Cmd::Abort) return go(State::Safe, Reason::AbortCmd, now, out);
    if (!in.key) return go(State::Safe, Reason::KeyOff, now, out);
  }
  // 3. Per-state logic.
  switch (state_) {
    case State::Safe:
      if (in.cmd == Cmd::Arm) {
        if (!in.key) return refuse(Reason::RefusedKey, out);
        if (key_cycle_required_) return refuse(Reason::RefusedKeyCycle, out);
        if (!in.continuity) return refuse(Reason::RefusedContinuity, out);
        return go(State::Armed, Reason::ArmedOk, now, out);
      }
      if (in.cmd == Cmd::Fire) return refuse(Reason::RefusedState, out);
      return 0;
    case State::Armed:
      if (in.cmd == Cmd::Disarm) return go(State::Safe, Reason::DisarmCmd, now, out);
      if (!in.continuity) return go(State::Safe, Reason::ContinuityLost, now, out);
      if (!heartbeat_ok(now)) return go(State::Safe, Reason::HeartbeatLost, now, out);
      if (now - entered_ms_ >= cfg_.arm_timeout_ms) return go(State::Safe, Reason::ArmTimeout, now, out);
      if (in.cmd == Cmd::Fire) return go(State::Countdown, Reason::FireCmd, now, out);
      return 0;
    case State::Countdown:
      if (in.cmd == Cmd::Disarm) return go(State::Safe, Reason::DisarmCmd, now, out);
      if (!in.continuity) return go(State::Safe, Reason::ContinuityLost, now, out);
      if (!heartbeat_ok(now)) return go(State::Safe, Reason::HeartbeatLost, now, out);
      if (now - entered_ms_ >= cfg_.countdown_ms) return go(State::Firing, Reason::CountdownDone, now, out);
      return 0;
    case State::Firing:
      // Continuity opens as the igniter burns; the pulse ends on its own.
      if (now - entered_ms_ >= cfg_.fire_pulse_ms) return go(State::Safe, Reason::FireComplete, now, out);
      return 0;
    case State::Lockout:
      return 0;
  }
  return 0;
}

}  // namespace hotfire

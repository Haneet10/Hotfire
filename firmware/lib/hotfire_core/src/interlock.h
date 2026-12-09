// Ignition safety interlock. A line-for-line port of hotfire/interlock.py;
// both are replayed against tests/golden/interlock.txt in CI.
//
// The relay output is true ONLY in State::Firing. Arming needs the physical
// key AND a host ARM command AND igniter continuity AND no sensor fault.
// Key off, ABORT, heartbeat loss, continuity loss, arm timeout or a fault
// drop to Safe/Lockout immediately; re-arming needs a key cycle.
#pragma once

#include <stdint.h>

namespace hotfire {

enum class State : uint8_t { Safe = 0, Armed = 1, Countdown = 2, Firing = 3, Lockout = 4 };

enum class Cmd : uint8_t {
  None = 0, Arm = 1, Disarm = 2, Fire = 3, Abort = 4, Tare = 5, Heartbeat = 6
};

enum class Reason : uint8_t {
  None = 0, ArmedOk = 1, DisarmCmd = 2, AbortCmd = 3, KeyOff = 4, ContinuityLost = 5,
  HeartbeatLost = 6, ArmTimeout = 7, CountdownDone = 8, FireComplete = 9, SensorFault = 10,
  FaultCleared = 11, RefusedKey = 12, RefusedContinuity = 13, RefusedFault = 14,
  RefusedKeyCycle = 15, RefusedState = 16, FireCmd = 17, RefusedValue = 18
};

struct InterlockConfig {
  uint32_t heartbeat_timeout_ms = 500;
  uint32_t countdown_ms = 3000;
  uint32_t fire_pulse_ms = 1500;
  uint32_t arm_timeout_ms = 60000;
};

struct InterlockInputs {
  uint32_t now_ms;
  bool key;
  bool continuity;
  bool fault;
  Cmd cmd;
};

struct Transition {
  State src;
  State dst;
  Reason reason;
};

class Interlock {
 public:
  explicit Interlock(const InterlockConfig& cfg = InterlockConfig()) : cfg_(cfg) {}

  // Advance one tick. Writes at most one transition; returns how many (0/1).
  int step(const InterlockInputs& in, Transition* out);

  State state() const { return state_; }
  bool relay() const { return state_ == State::Firing; }
  bool heartbeat_ok(uint32_t now_ms) const;

 private:
  int go(State dst, Reason reason, uint32_t now_ms, Transition* out);
  int refuse(Reason reason, Transition* out);

  InterlockConfig cfg_;
  State state_ = State::Safe;
  uint32_t entered_ms_ = 0;
  uint32_t last_heartbeat_ms_ = 0;
  bool have_heartbeat_ = false;
  bool key_cycle_required_ = false;
};

}  // namespace hotfire

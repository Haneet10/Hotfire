// Asymmetric debouncer for switch inputs.
//
// The arm key uses a long "on" delay and a zero "off" delay: turning the key
// on must be deliberate, turning it off must act on the very next tick.
#pragma once

#include <stdint.h>

namespace hotfire {

class Debouncer {
 public:
  Debouncer(uint32_t on_ms, uint32_t off_ms) : on_ms_(on_ms), off_ms_(off_ms) {}

  bool update(bool raw, uint32_t now_ms) {
    if (raw == state_) {
      pending_ = false;
      return state_;
    }
    if (!pending_) {
      pending_ = true;
      since_ms_ = now_ms;
    }
    if (now_ms - since_ms_ >= (raw ? on_ms_ : off_ms_)) {
      state_ = raw;
      pending_ = false;
    }
    return state_;
  }

  bool state() const { return state_; }

 private:
  uint32_t on_ms_;
  uint32_t off_ms_;
  uint32_t since_ms_ = 0;
  bool state_ = false;
  bool pending_ = false;
};

}  // namespace hotfire

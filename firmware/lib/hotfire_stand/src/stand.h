// The test-stand application: everything the ESP32 does, minus the pins.
//
// Call tick() at 1 kHz. Each tick:
//   1. reads host bytes and handles every complete COMMAND / CALIBRATE frame,
//   2. debounces the key and continuity inputs,
//   3. steps the interlock (faults come from the HX711 and MAX31855 drivers),
//   4. drives the relay (interlock FIRING *and* the raw key line) and lamp,
//   5. sends a SAMPLE for each HX711 conversion, EVENTs for transitions and
//      refusals, and a HELLO with the calibration once a second.
//
// TARE (SAFE only) averages the next tare_samples conversions into a new
// zero offset; CALIBRATE (SAFE only) replaces slope and offset. Both are
// written to non-volatile storage and acknowledged with a HELLO.
#pragma once

#include <stdint.h>

#include "calibration.h"
#include "debounce.h"
#include "hal.h"
#include "hx711.h"
#include "interlock.h"
#include "max31855.h"
#include "protocol.h"

namespace hotfire {

struct StandConfig {
  uint16_t sample_hz = 80;
  uint32_t hello_period_ms = 1000;
  uint16_t tare_samples = 40;  // half a second at 80 SPS
  uint32_t key_on_ms = 50;     // key must read on this long
  uint32_t continuity_on_ms = 20;
  uint32_t continuity_off_ms = 3;
  Calibration default_calibration{4302.0f, 0};
  InterlockConfig interlock{};
};

class Stand {
 public:
  explicit Stand(Hal& hal, const StandConfig& cfg = StandConfig());

  void begin();
  void tick();

  State state() const { return lock_.state(); }
  const Calibration& calibration() const { return cal_; }
  bool taring() const { return tare_left_ > 0; }
  uint8_t flags() const { return flags_; }
  uint32_t now_ms() const { return ms_; }
  uint32_t frames_sent() const { return frames_; }
  uint32_t rx_errors() const { return rx_.errors(); }

 private:
  void handle_frame();
  void handle_command(Cmd cmd);
  void handle_calibrate(const Calibrate& c);
  void step_lock(Cmd cmd);
  void refuse(Reason reason);
  void send_hello();
  void send_event(const Transition& tr);
  void send_sample(int32_t raw);
  template <typename T>
  void send(const T& frame);
  void save_calibration();

  Hal& hal_;
  StandConfig cfg_;
  Interlock lock_;
  Hx711 hx_;
  Max31855 tc_;
  Debouncer key_;
  Debouncer continuity_;
  FrameDecoder rx_;
  Calibration cal_;

  uint32_t last_us_ = 0;
  uint32_t sub_ms_us_ = 0;
  uint32_t ms_ = 0;  // own millisecond clock: wrap-safe across micros() rollover
  uint32_t next_hello_ms_ = 0;
  uint16_t seq_ = 0;
  uint32_t frames_ = 0;
  uint8_t flags_ = 0;
  bool key_raw_ = false;
  bool commanded_ = false;  // a command already stepped the interlock this tick

  uint16_t tare_left_ = 0;
  int64_t tare_sum_ = 0;
};

}  // namespace hotfire

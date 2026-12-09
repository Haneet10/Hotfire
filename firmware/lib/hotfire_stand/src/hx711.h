// HX711 24-bit load-cell ADC, bit-banged and non-blocking.
//
// Datasheet (Avia Semiconductor HX711, rev 2.0): DOUT goes low when a
// conversion is ready; each rising SCK edge shifts out one bit, MSB first,
// 24 bits of two's complement; 1-3 extra pulses select the next channel and
// gain (25 = A/128, 26 = B/32, 27 = A/64). SCK held high for more than 60 us
// powers the chip down, so the read runs with interrupts off. With RATE tied
// high the chip converts at 80 SPS.
#pragma once

#include <stdint.h>

#include "hal.h"

namespace hotfire {

class Hx711 {
 public:
  enum class Gain : uint8_t { A128 = 25, B32 = 26, A64 = 27 };

  struct Config {
    Gain gain = Gain::A128;
    uint32_t sample_hz = 80;
    uint32_t timeout_us = 100000;  // no conversion for this long = fault
    uint8_t too_fast_limit = 3;    // consecutive early "ready"s = DOUT stuck low
  };

  explicit Hx711(Hal& hal) : Hx711(hal, Config()) {}
  Hx711(Hal& hal, const Config& cfg) : hal_(hal), cfg_(cfg) {}

  void begin(uint32_t now_us);

  // Call often (every loop tick). Returns true and writes *raw when a
  // conversion was ready and has been clocked out.
  bool poll(uint32_t now_us, int32_t* raw);

  // True while the chip is not answering: no conversion for timeout_us
  // (unplugged, unpowered) or conversions arriving impossibly fast (DOUT
  // shorted low). Clears on the next healthy conversion.
  bool fault() const { return timeout_ || stuck_; }

  static int32_t sign_extend24(uint32_t v);

 private:
  uint32_t shift_in();

  Hal& hal_;
  Config cfg_;
  uint32_t last_us_ = 0;
  bool have_sample_ = false;
  bool timeout_ = false;
  bool stuck_ = false;
  uint8_t early_ = 0;
};

}  // namespace hotfire

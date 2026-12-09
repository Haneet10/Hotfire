// MAX31855 cold-junction-compensated K-type thermocouple converter.
//
// Datasheet (Maxim MAX31855, rev 5) 32-bit frame:
//   D31..D18  thermocouple temperature, 14-bit two's complement, 0.25 C/LSB
//   D16       fault (any of D2..D0)
//   D15..D4   internal (cold-junction) temperature, 12-bit, 0.0625 C/LSB
//   D2 SCV    thermocouple shorted to VCC
//   D1 SCG    thermocouple shorted to GND
//   D0 OC     thermocouple open
// A conversion takes up to 100 ms, so reading faster returns repeats.
#pragma once

#include <stdint.h>

#include "hal.h"

namespace hotfire {

enum TcFault : uint8_t {
  kTcOpen = 0x01,
  kTcShortGnd = 0x02,
  kTcShortVcc = 0x04,
  kTcNoResponse = 0x80,  // all-zero frame: MISO stuck low or chip missing
};

struct TcReading {
  int16_t temp_q;      // thermocouple, quarter degrees C
  int16_t internal_q;  // cold junction, sixteenths of a degree C
  uint8_t faults;      // TcFault bits, 0 when healthy
};

TcReading decode_max31855(uint32_t frame);

class Max31855 {
 public:
  explicit Max31855(Hal& hal, uint32_t period_us = 100000, uint8_t fault_after = 3)
      : hal_(hal), period_us_(period_us), fault_after_(fault_after) {}

  // Reads a new frame once per period. Returns true when it did.
  bool poll(uint32_t now_us);

  // Last good temperature (quarter degrees C). Held through faults.
  int16_t temp_q() const { return temp_q_; }
  uint8_t last_faults() const { return last_faults_; }
  // A single noisy frame (SCV/SCG glitches are common next to a relay) is
  // ignored; fault_after consecutive bad frames latch the fault.
  bool fault() const { return bad_ >= fault_after_; }

 private:
  Hal& hal_;
  uint32_t period_us_;
  uint8_t fault_after_;
  uint32_t next_us_ = 0;
  bool started_ = false;
  int16_t temp_q_ = 0;
  uint8_t last_faults_ = 0;
  uint8_t bad_ = 0;
};

}  // namespace hotfire

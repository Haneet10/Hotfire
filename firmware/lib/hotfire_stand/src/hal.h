// Hardware abstraction for the test-stand application.
//
// Everything above this interface (drivers, interlock, protocol, the stand
// loop) is plain C++ that builds and runs on a PC, which is how the native
// tests and the firmware-in-the-loop run (firmware/sitl/) exercise the exact
// code that ships to the ESP32. src/main.cpp implements it with the Arduino
// core; test/support/fake_hal.h implements it with simulated chips.
#pragma once

#include <stddef.h>
#include <stdint.h>

namespace hotfire {

// Digital lines. Inputs are logical ("key is on"), so pull-ups and
// active-low wiring stay inside the board-specific implementation; the
// HX711 lines are raw levels because the driver bit-bangs them.
enum class Line : uint8_t {
  HxDout,      // in:  HX711 data out (low = conversion ready)
  HxSck,       // out: HX711 clock (high > 60 us powers the chip down)
  Key,         // in:  physical arm key switch is on
  Continuity,  // in:  igniter continuity loop is closed
  Relay,       // out: ignition relay coil
  ArmedLamp,   // out: panel lamp, lit while ARMED / COUNTDOWN / FIRING
};

class Hal {
 public:
  virtual ~Hal() = default;

  // Free-running microsecond clock; wraps every 71.6 minutes.
  virtual uint32_t micros() = 0;
  virtual void delay_us(uint32_t us) = 0;

  virtual bool read(Line line) = 0;
  virtual void write(Line line, bool level) = 0;

  // Interrupts off around the HX711 bit-bang: a clock pulse stretched past
  // 60 us by an ISR would power the chip down mid-read.
  virtual void critical_begin() = 0;
  virtual void critical_end() = 0;

  // One 32-bit MAX31855 transaction (CS low, 32 clocks, CS high).
  virtual uint32_t thermocouple_read32() = 0;

  // USB serial to the host.
  virtual size_t serial_write(const uint8_t* data, size_t len) = 0;
  virtual int serial_read() = 0;  // next byte, or -1 if none waiting

  // Non-volatile storage for the calibration record (NVS on the ESP32).
  // load returns the number of bytes read (0 if nothing stored).
  virtual size_t store_load(uint8_t* data, size_t cap) = 0;
  virtual bool store_save(const uint8_t* data, size_t len) = 0;
};

}  // namespace hotfire

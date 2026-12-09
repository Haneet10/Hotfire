// Hotfire test-stand firmware for the ESP32 (Arduino core).
//
// This file is only the board glue: it implements hotfire::Hal with
// Arduino calls and runs hotfire::Stand at 1 kHz. Everything that decides
// anything lives in lib/ and is tested natively (make -C firmware test).

#include <Arduino.h>
#include <Preferences.h>
#include <SPI.h>

#include "pins.h"
#include "stand.h"

namespace {

portMUX_TYPE hx_mux = portMUX_INITIALIZER_UNLOCKED;

class Esp32Hal final : public hotfire::Hal {
 public:
  void begin() {
    // Relay first: it must be low before anything else runs.
    pinMode(HF_PIN_RELAY, OUTPUT);
    digitalWrite(HF_PIN_RELAY, LOW);
    pinMode(HF_PIN_ARMED_LAMP, OUTPUT);
    digitalWrite(HF_PIN_ARMED_LAMP, LOW);
    pinMode(HF_PIN_HX711_SCK, OUTPUT);
    digitalWrite(HF_PIN_HX711_SCK, LOW);
    pinMode(HF_PIN_HX711_DOUT, INPUT);
    pinMode(HF_PIN_KEY, INPUT_PULLUP);
    pinMode(HF_PIN_CONTINUITY, INPUT_PULLUP);
    pinMode(HF_PIN_TC_CS, OUTPUT);
    digitalWrite(HF_PIN_TC_CS, HIGH);
    SPI.begin(HF_PIN_TC_SCK, HF_PIN_TC_MISO, -1, HF_PIN_TC_CS);
    Serial.setRxBufferSize(512);
    Serial.begin(HF_SERIAL_BAUD);
    prefs_.begin("hotfire", false);
  }

  uint32_t micros() override { return static_cast<uint32_t>(::micros()); }
  void delay_us(uint32_t us) override { delayMicroseconds(us); }

  bool read(hotfire::Line line) override {
    switch (line) {
      case hotfire::Line::HxDout: return digitalRead(HF_PIN_HX711_DOUT) == HIGH;
      case hotfire::Line::Key: return digitalRead(HF_PIN_KEY) == LOW;  // active low
      case hotfire::Line::Continuity: return digitalRead(HF_PIN_CONTINUITY) == LOW;
      default: return false;
    }
  }

  void write(hotfire::Line line, bool level) override {
    const uint8_t v = level ? HIGH : LOW;
    switch (line) {
      case hotfire::Line::HxSck: digitalWrite(HF_PIN_HX711_SCK, v); break;
      case hotfire::Line::Relay: digitalWrite(HF_PIN_RELAY, v); break;
      case hotfire::Line::ArmedLamp: digitalWrite(HF_PIN_ARMED_LAMP, v); break;
      default: break;
    }
  }

  void critical_begin() override { portENTER_CRITICAL(&hx_mux); }
  void critical_end() override { portEXIT_CRITICAL(&hx_mux); }

  uint32_t thermocouple_read32() override {
    // MAX31855: 5 MHz max, data valid on the falling edge -> SPI mode 0.
    SPI.beginTransaction(SPISettings(4000000, MSBFIRST, SPI_MODE0));
    digitalWrite(HF_PIN_TC_CS, LOW);
    const uint32_t frame = SPI.transfer32(0);
    digitalWrite(HF_PIN_TC_CS, HIGH);
    SPI.endTransaction();
    return frame;
  }

  size_t serial_write(const uint8_t* data, size_t len) override {
    return Serial.write(data, len);
  }
  int serial_read() override { return Serial.read(); }

  size_t store_load(uint8_t* data, size_t cap) override {
    return prefs_.getBytes("cal", data, cap);
  }
  bool store_save(const uint8_t* data, size_t len) override {
    return prefs_.putBytes("cal", data, len) == len;
  }

 private:
  Preferences prefs_;
};

Esp32Hal hal;
hotfire::Stand stand(hal);
uint32_t next_tick_us = 0;

}  // namespace

void setup() {
  hal.begin();
  stand.begin();
  next_tick_us = ::micros();
}

void loop() {
  const uint32_t now = ::micros();
  if (static_cast<int32_t>(now - next_tick_us) < 0) return;
  // Fixed 1 kHz schedule; after a long stall (flash write) resync instead of
  // running a burst of catch-up ticks.
  next_tick_us = (now - next_tick_us > 10000u) ? now + 1000u : next_tick_us + 1000u;
  stand.tick();
}

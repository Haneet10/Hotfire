// A simulated board for native tests and the firmware-in-the-loop run.
//
// It models the chips at the pin level rather than faking the drivers'
// results: the HX711 shifts its conversion out one bit per rising SCK edge
// and powers down if SCK stays high past 60 us; the MAX31855 returns raw
// 32-bit frames. So the drivers under test do exactly what they do on the
// ESP32.
#pragma once

#include <stdint.h>
#include <string.h>

#include <deque>
#include <functional>
#include <vector>

#include "hal.h"
#include "protocol.h"

namespace hotfire {

class FakeHal : public Hal {
 public:
  // ---- knobs the test turns -------------------------------------------
  uint32_t t_us = 0;
  bool key = false;
  bool continuity = true;
  bool hx_present = true;      // false: DOUT floats high, no conversions
  bool hx_dout_stuck_low = false;
  uint32_t hx_period_us = 12500;  // 80 SPS
  std::function<int32_t(uint32_t)> hx_value = [](uint32_t) { return 84210; };
  std::function<uint32_t(uint32_t)> tc_frame = [](uint32_t) { return 18u * 4u << 18; };
  bool store_fails = false;

  // ---- what the firmware did ---------------------------------------------
  bool relay = false;
  bool lamp = false;
  std::vector<uint8_t> tx;
  std::deque<uint8_t> rx;
  std::vector<uint8_t> store;
  uint32_t relay_on_us = 0;  // total time the relay was energised
  uint32_t hx_powerdowns = 0;
  uint32_t unprotected_pulses = 0;  // SCK pulses outside a critical section
  int critical_depth = 0;
  uint32_t tc_reads = 0;
  uint32_t store_writes = 0;

  void advance(uint32_t us) {
    if (relay) relay_on_us += us;
    t_us += us;
    hx_update();
  }

  // ---- Hal ---------------------------------------------------------------
  uint32_t micros() override { return t_us; }
  void delay_us(uint32_t us) override { advance(us); }

  bool read(Line line) override {
    switch (line) {
      case Line::HxDout:
        if (hx_dout_stuck_low) return false;
        if (!hx_present) return true;
        return hx_ready_ ? hx_dout_ : true;
      case Line::Key: return key;
      case Line::Continuity: return continuity;
      default: return false;
    }
  }

  void write(Line line, bool level) override {
    switch (line) {
      case Line::HxSck: hx_sck(level); break;
      case Line::Relay: relay = level; break;
      case Line::ArmedLamp: lamp = level; break;
      default: break;
    }
  }

  void critical_begin() override { ++critical_depth; }
  void critical_end() override { --critical_depth; }

  uint32_t thermocouple_read32() override {
    ++tc_reads;
    return tc_frame(t_us);
  }

  size_t serial_write(const uint8_t* data, size_t len) override {
    tx.insert(tx.end(), data, data + len);
    return len;
  }
  int serial_read() override {
    if (rx.empty()) return -1;
    int b = rx.front();
    rx.pop_front();
    return b;
  }

  size_t store_load(uint8_t* data, size_t cap) override {
    if (store.empty() || store.size() > cap) return 0;
    memcpy(data, store.data(), store.size());
    return store.size();
  }
  bool store_save(const uint8_t* data, size_t len) override {
    if (store_fails) return false;
    store.assign(data, data + len);
    ++store_writes;
    return true;
  }

  // ---- helpers -------------------------------------------------------------
  template <typename T>
  void send_to_device(const T& frame) {
    uint8_t wire[kMaxWire];
    size_t n = encode(frame, wire);
    rx.insert(rx.end(), wire, wire + n);
  }

 private:
  void hx_update() {
    if (!hx_present || hx_down_) return;
    if (!hx_started_) {  // first conversion one period after power-up
      hx_started_ = true;
      hx_next_us_ = t_us + hx_period_us;
    }
    // Signed differences: the model must survive the micros() wrap too.
    if (!hx_ready_ && !hx_shifting_ && static_cast<int32_t>(t_us - hx_next_us_) >= 0) {
      hx_word_ = static_cast<uint32_t>(hx_value(t_us)) & 0xFFFFFFu;
      hx_ready_ = true;
      hx_bit_ = 0;
      hx_dout_ = false;  // DOUT low = ready
    }
  }

  void hx_sck(bool level) {
    if (level == hx_sck_) return;
    hx_sck_ = level;
    if (level) {
      hx_rise_us_ = t_us;
      if (critical_depth == 0) ++unprotected_pulses;
      if (hx_down_) return;
      if (hx_ready_) {
        hx_shifting_ = true;
        if (hx_bit_ < 24) {
          hx_dout_ = (hx_word_ >> (23 - hx_bit_)) & 1u;
        } else {
          hx_dout_ = true;  // 25th..27th pulse: gain select, DOUT returns high
        }
        ++hx_bit_;
      }
    } else {
      if (t_us - hx_rise_us_ > 60) {  // datasheet: >60 us high = power down
        ++hx_powerdowns;
        hx_down_ = true;
      }
      if (hx_down_) {  // SCK low again wakes the chip; it restarts converting
        hx_down_ = false;
        hx_ready_ = hx_shifting_ = false;
        hx_next_us_ = t_us + hx_period_us * 4;
        return;
      }
      if (hx_shifting_ && hx_bit_ >= 25) {
        hx_ready_ = hx_shifting_ = false;
        hx_next_us_ += hx_period_us;
        if (static_cast<int32_t>(hx_next_us_ - t_us) <= 0) hx_next_us_ = t_us + 1;
      }
    }
  }

  bool hx_sck_ = false;
  bool hx_ready_ = false;
  bool hx_shifting_ = false;
  bool hx_dout_ = true;
  bool hx_down_ = false;
  bool hx_started_ = false;
  uint32_t hx_word_ = 0;
  uint32_t hx_bit_ = 0;
  uint32_t hx_next_us_ = 0;
  uint32_t hx_rise_us_ = 0;
};

// Decodes everything the device sent, in order.
struct Received {
  std::vector<Hello> hellos;
  std::vector<Sample> samples;
  std::vector<Event> events;
  uint32_t errors = 0;
};

inline Received parse(const std::vector<uint8_t>& wire) {
  Received r;
  FrameDecoder dec;
  for (uint8_t b : wire) {
    if (!dec.feed(b)) continue;
    switch (dec.type()) {
      case FrameType::Hello: {
        Hello h{};
        if (read_payload(dec.payload(), dec.length(), &h)) r.hellos.push_back(h);
        break;
      }
      case FrameType::Sample: {
        Sample s{};
        if (read_payload(dec.payload(), dec.length(), &s)) r.samples.push_back(s);
        break;
      }
      case FrameType::Event: {
        Event e{};
        if (read_payload(dec.payload(), dec.length(), &e)) r.events.push_back(e);
        break;
      }
      default: break;
    }
  }
  r.errors = dec.errors();
  return r;
}

}  // namespace hotfire

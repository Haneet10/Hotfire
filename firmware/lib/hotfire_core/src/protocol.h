// Hotfire serial wire protocol (device side). Mirrors hotfire/protocol.py.
//
//   wire    = COBS(payload || crc16_le(payload)) || 0x00
//   payload = type:u8 seq:u16 t_us:u32 body...   (little-endian)
//
// No heap, no exceptions: safe to call from the ESP32 sampling loop.
// See docs/protocol.md for the full specification.
#pragma once

#include <stddef.h>
#include <stdint.h>

namespace hotfire {

constexpr uint8_t kProtocolVersion = 1;
constexpr size_t kHeaderSize = 7;
constexpr size_t kMaxPayload = 64;
// COBS adds one byte per 254, plus the CRC (2) and the delimiter (1).
constexpr size_t kMaxWire = kMaxPayload + 2 + (kMaxPayload + 2) / 254 + 1 + 1;

enum class FrameType : uint8_t {
  Hello = 0x01, Sample = 0x02, Event = 0x03, Command = 0x10, Calibrate = 0x11
};

enum Flags : uint8_t {
  kFlagKey = 0x01,
  kFlagContinuity = 0x02,
  kFlagRelay = 0x04,
  kFlagTcFault = 0x08,
  kFlagLoadCellFault = 0x10,
  kFlagHeartbeat = 0x20,
};

struct Hello {
  uint16_t seq;
  uint32_t t_us;
  uint8_t protocol;
  uint16_t sample_hz;
  float counts_per_newton;
  int32_t zero_offset;
};

struct Sample {
  uint16_t seq;
  uint32_t t_us;
  int32_t load_raw;  // signed 24-bit HX711 reading
  int16_t temp_q;    // MAX31855 temperature, quarter degrees C
  uint8_t state;
  uint8_t flags;
};

struct Event {
  uint16_t seq;
  uint32_t t_us;
  uint8_t from_state;
  uint8_t to_state;
  uint8_t reason;
};

struct Command {
  uint16_t seq;
  uint32_t t_us;
  uint8_t command;
};

// Host -> device: store a new load-cell calibration (accepted only in SAFE).
struct Calibrate {
  uint16_t seq;
  uint32_t t_us;
  float counts_per_newton;
  int32_t zero_offset;
};

uint16_t crc16_ccitt(const uint8_t* data, size_t len, uint16_t crc = 0xFFFF);

// Returns bytes written to `out` (capacity >= len + len / 254 + 1).
size_t cobs_encode(const uint8_t* in, size_t len, uint8_t* out);
// Returns bytes written to `out`, or 0 on malformed input.
size_t cobs_decode(const uint8_t* in, size_t len, uint8_t* out, size_t out_cap);

// Payload serialisers: return payload length written to `out` (>= kMaxPayload).
size_t write_payload(const Hello& f, uint8_t* out);
size_t write_payload(const Sample& f, uint8_t* out);
size_t write_payload(const Event& f, uint8_t* out);
size_t write_payload(const Command& f, uint8_t* out);
size_t write_payload(const Calibrate& f, uint8_t* out);

// Payload parsers: return false if the type or length does not match.
bool read_payload(const uint8_t* p, size_t n, Hello* f);
bool read_payload(const uint8_t* p, size_t n, Sample* f);
bool read_payload(const uint8_t* p, size_t n, Event* f);
bool read_payload(const uint8_t* p, size_t n, Command* f);
bool read_payload(const uint8_t* p, size_t n, Calibrate* f);

// Append CRC, COBS-encode and terminate. Returns wire length (<= kMaxWire).
size_t frame_payload(const uint8_t* payload, size_t n, uint8_t* wire);

template <typename T>
size_t encode(const T& frame, uint8_t* wire) {
  uint8_t payload[kMaxPayload];
  size_t n = write_payload(frame, payload);
  return frame_payload(payload, n, wire);
}

// Byte-at-a-time receiver for host commands. Resynchronises on 0x00.
class FrameDecoder {
 public:
  // Feed one byte; returns true when a CRC-valid payload is ready.
  bool feed(uint8_t byte);
  const uint8_t* payload() const { return payload_; }
  size_t length() const { return length_; }
  FrameType type() const { return static_cast<FrameType>(payload_[0]); }
  uint32_t errors() const { return errors_; }

 private:
  uint8_t buf_[kMaxWire];
  size_t fill_ = 0;
  bool overflow_ = false;
  uint8_t payload_[kMaxPayload + 2];
  size_t length_ = 0;
  uint32_t errors_ = 0;
};

}  // namespace hotfire

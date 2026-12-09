#include "protocol.h"

#include <string.h>

namespace hotfire {
namespace {

void put_u8(uint8_t*& p, uint8_t v) { *p++ = v; }
void put_u16(uint8_t*& p, uint16_t v) {
  *p++ = static_cast<uint8_t>(v);
  *p++ = static_cast<uint8_t>(v >> 8);
}
void put_u32(uint8_t*& p, uint32_t v) {
  for (int i = 0; i < 4; ++i) *p++ = static_cast<uint8_t>(v >> (8 * i));
}
uint16_t get_u16(const uint8_t* p) { return static_cast<uint16_t>(p[0] | (p[1] << 8)); }
uint32_t get_u32(const uint8_t* p) {
  return static_cast<uint32_t>(p[0]) | (static_cast<uint32_t>(p[1]) << 8) |
         (static_cast<uint32_t>(p[2]) << 16) | (static_cast<uint32_t>(p[3]) << 24);
}

uint8_t* header(uint8_t* p, FrameType type, uint16_t seq, uint32_t t_us) {
  put_u8(p, static_cast<uint8_t>(type));
  put_u16(p, seq);
  put_u32(p, t_us);
  return p;
}

bool check_header(const uint8_t* p, size_t n, FrameType type, size_t body, uint16_t* seq,
                  uint32_t* t_us) {
  if (n != kHeaderSize + body || p[0] != static_cast<uint8_t>(type)) return false;
  *seq = get_u16(p + 1);
  *t_us = get_u32(p + 3);
  return true;
}

}  // namespace

uint16_t crc16_ccitt(const uint8_t* data, size_t len, uint16_t crc) {
  for (size_t i = 0; i < len; ++i) {
    crc = static_cast<uint16_t>(crc ^ (data[i] << 8));
    for (int b = 0; b < 8; ++b) {
      crc = (crc & 0x8000) ? static_cast<uint16_t>((crc << 1) ^ 0x1021)
                           : static_cast<uint16_t>(crc << 1);
    }
  }
  return crc;
}

size_t cobs_encode(const uint8_t* in, size_t len, uint8_t* out) {
  size_t code_index = 0;
  size_t o = 1;
  uint8_t code = 1;
  for (size_t i = 0; i < len; ++i) {
    if (in[i] == 0) {
      out[code_index] = code;
      code_index = o++;
      code = 1;
    } else {
      out[o++] = in[i];
      if (++code == 0xFF) {
        out[code_index] = code;
        code_index = o++;
        code = 1;
      }
    }
  }
  out[code_index] = code;
  return o;
}

size_t cobs_decode(const uint8_t* in, size_t len, uint8_t* out, size_t out_cap) {
  size_t i = 0;
  size_t o = 0;
  while (i < len) {
    uint8_t code = in[i];
    if (code == 0 || i + code > len) return 0;
    for (size_t k = 1; k < code; ++k) {
      if (in[i + k] == 0 || o >= out_cap) return 0;
      out[o++] = in[i + k];
    }
    i += code;
    if (code != 0xFF && i < len) {
      if (o >= out_cap) return 0;
      out[o++] = 0;
    }
  }
  return o;
}

size_t write_payload(const Hello& f, uint8_t* out) {
  uint8_t* p = header(out, FrameType::Hello, f.seq, f.t_us);
  put_u8(p, f.protocol);
  put_u16(p, f.sample_hz);
  uint32_t bits;
  memcpy(&bits, &f.counts_per_newton, sizeof bits);  // IEEE-754 binary32
  put_u32(p, bits);
  put_u32(p, static_cast<uint32_t>(f.zero_offset));
  return static_cast<size_t>(p - out);
}

size_t write_payload(const Sample& f, uint8_t* out) {
  uint8_t* p = header(out, FrameType::Sample, f.seq, f.t_us);
  put_u32(p, static_cast<uint32_t>(f.load_raw));
  put_u16(p, static_cast<uint16_t>(f.temp_q));
  put_u8(p, f.state);
  put_u8(p, f.flags);
  return static_cast<size_t>(p - out);
}

size_t write_payload(const Event& f, uint8_t* out) {
  uint8_t* p = header(out, FrameType::Event, f.seq, f.t_us);
  put_u8(p, f.from_state);
  put_u8(p, f.to_state);
  put_u8(p, f.reason);
  return static_cast<size_t>(p - out);
}

size_t write_payload(const Command& f, uint8_t* out) {
  uint8_t* p = header(out, FrameType::Command, f.seq, f.t_us);
  put_u8(p, f.command);
  return static_cast<size_t>(p - out);
}

size_t write_payload(const Calibrate& f, uint8_t* out) {
  uint8_t* p = header(out, FrameType::Calibrate, f.seq, f.t_us);
  uint32_t bits;
  memcpy(&bits, &f.counts_per_newton, sizeof bits);
  put_u32(p, bits);
  put_u32(p, static_cast<uint32_t>(f.zero_offset));
  return static_cast<size_t>(p - out);
}

bool read_payload(const uint8_t* p, size_t n, Hello* f) {
  if (!check_header(p, n, FrameType::Hello, 11, &f->seq, &f->t_us)) return false;
  f->protocol = p[7];
  f->sample_hz = get_u16(p + 8);
  uint32_t bits = get_u32(p + 10);
  memcpy(&f->counts_per_newton, &bits, sizeof bits);
  f->zero_offset = static_cast<int32_t>(get_u32(p + 14));
  return true;
}

bool read_payload(const uint8_t* p, size_t n, Sample* f) {
  if (!check_header(p, n, FrameType::Sample, 8, &f->seq, &f->t_us)) return false;
  f->load_raw = static_cast<int32_t>(get_u32(p + 7));
  f->temp_q = static_cast<int16_t>(get_u16(p + 11));
  f->state = p[13];
  f->flags = p[14];
  return true;
}

bool read_payload(const uint8_t* p, size_t n, Event* f) {
  if (!check_header(p, n, FrameType::Event, 3, &f->seq, &f->t_us)) return false;
  f->from_state = p[7];
  f->to_state = p[8];
  f->reason = p[9];
  return true;
}

bool read_payload(const uint8_t* p, size_t n, Command* f) {
  if (!check_header(p, n, FrameType::Command, 1, &f->seq, &f->t_us)) return false;
  f->command = p[7];
  return true;
}

bool read_payload(const uint8_t* p, size_t n, Calibrate* f) {
  if (!check_header(p, n, FrameType::Calibrate, 8, &f->seq, &f->t_us)) return false;
  uint32_t bits = get_u32(p + 7);
  memcpy(&f->counts_per_newton, &bits, sizeof bits);
  f->zero_offset = static_cast<int32_t>(get_u32(p + 11));
  return true;
}

size_t frame_payload(const uint8_t* payload, size_t n, uint8_t* wire) {
  uint8_t raw[kMaxPayload + 2];
  if (n > kMaxPayload) return 0;
  memcpy(raw, payload, n);
  uint16_t crc = crc16_ccitt(payload, n);
  raw[n] = static_cast<uint8_t>(crc);
  raw[n + 1] = static_cast<uint8_t>(crc >> 8);
  size_t len = cobs_encode(raw, n + 2, wire);
  wire[len++] = 0;
  return len;
}

bool FrameDecoder::feed(uint8_t byte) {
  if (byte != 0) {
    if (fill_ < sizeof buf_) {
      buf_[fill_++] = byte;
    } else {
      overflow_ = true;  // runaway frame: drop it at the next delimiter
    }
    return false;
  }
  if (fill_ == 0) return false;
  size_t n = overflow_ ? 0 : cobs_decode(buf_, fill_, payload_, sizeof payload_);
  fill_ = 0;
  overflow_ = false;
  if (n < kHeaderSize + 2 ||
      crc16_ccitt(payload_, n - 2) != get_u16(payload_ + n - 2)) {
    ++errors_;
    return false;
  }
  length_ = n - 2;
  return true;
}

}  // namespace hotfire

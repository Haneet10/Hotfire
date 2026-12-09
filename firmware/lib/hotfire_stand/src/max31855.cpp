#include "max31855.h"

namespace hotfire {

static int16_t sign_extend(uint32_t v, unsigned bits) {
  const uint32_t sign = 1u << (bits - 1);
  const uint32_t mask = (1u << bits) - 1u;
  v &= mask;
  int32_t s = (v & sign) ? static_cast<int32_t>(v) - static_cast<int32_t>(1u << bits)
                         : static_cast<int32_t>(v);
  return static_cast<int16_t>(s);
}

TcReading decode_max31855(uint32_t frame) {
  TcReading r{};
  r.temp_q = sign_extend(frame >> 18, 14);
  r.internal_q = sign_extend(frame >> 4, 12);
  r.faults = static_cast<uint8_t>(frame & 0x07u);
  if ((frame & 0x10000u) && r.faults == 0) r.faults = kTcOpen;  // fault bit with no cause
  if (frame == 0) r.faults = kTcNoResponse;
  return r;
}

bool Max31855::poll(uint32_t now_us) {
  if (started_ && static_cast<int32_t>(now_us - next_us_) < 0) return false;
  started_ = true;
  next_us_ = now_us + period_us_;
  TcReading r = decode_max31855(hal_.thermocouple_read32());
  last_faults_ = r.faults;
  if (r.faults) {
    if (bad_ < 255) ++bad_;
  } else {
    bad_ = 0;
    temp_q_ = r.temp_q;
  }
  return true;
}

}  // namespace hotfire

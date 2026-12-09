#include "calibration.h"

#include <string.h>

#include "protocol.h"

namespace hotfire {

static constexpr uint8_t kMagic[4] = {'H', 'F', 'C', 'L'};
static constexpr uint8_t kVersion = 1;

bool calibration_valid(float cpn, int32_t zero) {
  // NaN fails every comparison, so test the "good" range positively.
  const float mag = cpn < 0.0f ? -cpn : cpn;
  if (!(mag >= 1.0f && mag <= 1.0e6f)) return false;
  return zero > -(1 << 23) && zero < (1 << 23);
}

size_t pack_calibration(const Calibration& cal, uint8_t* out) {
  memcpy(out, kMagic, 4);
  out[4] = kVersion;
  memcpy(out + 5, &cal.counts_per_newton, 4);  // little-endian on ESP32 and x86
  memcpy(out + 9, &cal.zero_offset, 4);
  const uint16_t crc = crc16_ccitt(out, 13);
  out[13] = static_cast<uint8_t>(crc);
  out[14] = static_cast<uint8_t>(crc >> 8);
  return kCalibrationRecordSize;
}

bool unpack_calibration(const uint8_t* in, size_t len, Calibration* cal) {
  if (len != kCalibrationRecordSize || memcmp(in, kMagic, 4) != 0 || in[4] != kVersion) {
    return false;
  }
  const uint16_t crc = static_cast<uint16_t>(in[13] | (in[14] << 8));
  if (crc16_ccitt(in, 13) != crc) return false;
  Calibration c{};
  memcpy(&c.counts_per_newton, in + 5, 4);
  memcpy(&c.zero_offset, in + 9, 4);
  if (!calibration_valid(c.counts_per_newton, c.zero_offset)) return false;
  *cal = c;
  return true;
}

}  // namespace hotfire

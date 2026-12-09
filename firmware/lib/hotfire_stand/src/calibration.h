// Load-cell calibration and its non-volatile record.
//
// thrust_N = (raw - zero_offset) / counts_per_newton
//
// The record is versioned and CRC-protected so a half-written flash page or
// a record from an older firmware is rejected and the defaults are used.
#pragma once

#include <stddef.h>
#include <stdint.h>

namespace hotfire {

struct Calibration {
  float counts_per_newton;
  int32_t zero_offset;
};

constexpr size_t kCalibrationRecordSize = 15;  // magic(4) ver(1) cpn(4) zero(4) crc(2)

// Finite, non-zero slope of plausible size, offset inside the 24-bit range.
// Negative slopes are allowed: a cell mounted in compression reads backwards.
bool calibration_valid(float counts_per_newton, int32_t zero_offset);

size_t pack_calibration(const Calibration& cal, uint8_t* out);
bool unpack_calibration(const uint8_t* in, size_t len, Calibration* cal);

}  // namespace hotfire

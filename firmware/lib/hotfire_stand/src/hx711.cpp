#include "hx711.h"

namespace hotfire {

int32_t Hx711::sign_extend24(uint32_t v) {
  v &= 0xFFFFFFu;
  return (v & 0x800000u) ? static_cast<int32_t>(v | 0xFF000000u) : static_cast<int32_t>(v);
}

void Hx711::begin(uint32_t now_us) {
  hal_.write(Line::HxSck, false);  // SCK low wakes the chip / keeps it awake
  last_us_ = now_us;
  have_sample_ = false;
  timeout_ = stuck_ = false;
  early_ = 0;
}

uint32_t Hx711::shift_in() {
  uint32_t value = 0;
  const uint8_t pulses = static_cast<uint8_t>(cfg_.gain);
  hal_.critical_begin();
  for (uint8_t i = 0; i < pulses; ++i) {
    hal_.write(Line::HxSck, true);
    hal_.delay_us(1);
    if (i < 24) value = (value << 1) | (hal_.read(Line::HxDout) ? 1u : 0u);
    hal_.write(Line::HxSck, false);
    hal_.delay_us(1);
  }
  hal_.critical_end();
  return value;
}

bool Hx711::poll(uint32_t now_us, int32_t* raw) {
  if (hal_.read(Line::HxDout)) {  // still converting
    if (now_us - last_us_ > cfg_.timeout_us) timeout_ = true;
    return false;
  }
  // A conversion takes 1/sample_hz; "ready" again in under half of that
  // means DOUT is held low by a fault, not by the chip.
  const uint32_t min_gap_us = 500000u / cfg_.sample_hz;
  if (have_sample_ && now_us - last_us_ < min_gap_us) {
    if (early_ < 255) ++early_;
    if (early_ >= cfg_.too_fast_limit) stuck_ = true;
  } else {
    early_ = 0;
    stuck_ = false;
  }
  *raw = sign_extend24(shift_in());
  last_us_ = now_us;
  have_sample_ = true;
  timeout_ = false;
  return !stuck_;
}

}  // namespace hotfire

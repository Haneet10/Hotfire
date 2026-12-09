#include "stand.h"

namespace hotfire {

static Hx711::Config hx_config(const StandConfig& cfg) {
  Hx711::Config c;
  c.sample_hz = cfg.sample_hz;
  return c;
}

Stand::Stand(Hal& hal, const StandConfig& cfg)
    : hal_(hal),
      cfg_(cfg),
      lock_(cfg.interlock),
      hx_(hal, hx_config(cfg)),
      tc_(hal),
      key_(cfg.key_on_ms, 0),
      continuity_(cfg.continuity_on_ms, cfg.continuity_off_ms),
      cal_(cfg.default_calibration) {}

void Stand::begin() {
  // Outputs to their safe level before anything else can run.
  hal_.write(Line::Relay, false);
  hal_.write(Line::ArmedLamp, false);
  uint8_t rec[kCalibrationRecordSize];
  const size_t n = hal_.store_load(rec, sizeof rec);
  Calibration stored{};
  if (n > 0 && unpack_calibration(rec, n, &stored)) cal_ = stored;
  last_us_ = hal_.micros();
  hx_.begin(last_us_);
  send_hello();
  next_hello_ms_ = cfg_.hello_period_ms;
}

template <typename T>
void Stand::send(const T& frame) {
  uint8_t wire[kMaxWire];
  const size_t n = encode(frame, wire);
  hal_.serial_write(wire, n);
  ++frames_;
}

void Stand::send_hello() {
  send(Hello{++seq_, hal_.micros(), kProtocolVersion, cfg_.sample_hz, cal_.counts_per_newton,
             cal_.zero_offset});
}

void Stand::send_event(const Transition& tr) {
  send(Event{++seq_, hal_.micros(), static_cast<uint8_t>(tr.src), static_cast<uint8_t>(tr.dst),
             static_cast<uint8_t>(tr.reason)});
}

void Stand::refuse(Reason reason) {
  const State s = lock_.state();
  send_event(Transition{s, s, reason});
}

void Stand::send_sample(int32_t raw) {
  send(Sample{++seq_, hal_.micros(), raw, tc_.temp_q(), static_cast<uint8_t>(lock_.state()),
              flags_});
}

void Stand::save_calibration() {
  uint8_t rec[kCalibrationRecordSize];
  const size_t n = pack_calibration(cal_, rec);
  hal_.store_save(rec, n);
}

void Stand::step_lock(Cmd cmd) {
  InterlockInputs in{ms_, key_.state(), continuity_.state(), hx_.fault() || tc_.fault(), cmd};
  Transition tr{};
  if (lock_.step(in, &tr)) send_event(tr);
}

void Stand::handle_command(Cmd cmd) {
  if (cmd == Cmd::Tare) {
    // Taring under load (or with the stand live) would zero out real thrust.
    if (lock_.state() != State::Safe) {
      refuse(Reason::RefusedState);
    } else if (hx_.fault()) {
      refuse(Reason::RefusedFault);
    } else if (tare_left_ == 0) {
      tare_left_ = cfg_.tare_samples;
      tare_sum_ = 0;
    }
  }
  // Every command, TARE included, is a heartbeat for the interlock.
  step_lock(cmd);
  commanded_ = true;
}

void Stand::handle_calibrate(const Calibrate& c) {
  if (lock_.state() != State::Safe) return refuse(Reason::RefusedState);
  if (!calibration_valid(c.counts_per_newton, c.zero_offset)) {
    return refuse(Reason::RefusedValue);
  }
  cal_ = Calibration{c.counts_per_newton, c.zero_offset};
  tare_left_ = 0;
  save_calibration();
  send_hello();  // the acknowledgement
}

void Stand::handle_frame() {
  const uint8_t* p = rx_.payload();
  const size_t n = rx_.length();
  switch (rx_.type()) {
    case FrameType::Command: {
      Command c{};
      if (read_payload(p, n, &c) && c.command >= 1 && c.command <= 6) {
        handle_command(static_cast<Cmd>(c.command));
      }
      break;
    }
    case FrameType::Calibrate: {
      Calibrate c{};
      if (read_payload(p, n, &c)) handle_calibrate(c);
      break;
    }
    default:
      break;  // device-to-host types echoed back, or garbage that passed CRC
  }
}

void Stand::tick() {
  const uint32_t now_us = hal_.micros();
  sub_ms_us_ += now_us - last_us_;  // unsigned: survives the micros() wrap
  last_us_ = now_us;
  ms_ += sub_ms_us_ / 1000u;
  sub_ms_us_ %= 1000u;

  // Inputs first, so commands see this tick's key and continuity.
  key_raw_ = hal_.read(Line::Key);
  key_.update(key_raw_, ms_);
  continuity_.update(hal_.read(Line::Continuity), ms_);
  tc_.poll(now_us);

  commanded_ = false;
  for (int budget = 64; budget > 0; --budget) {  // bounded: never starve the loop
    const int b = hal_.serial_read();
    if (b < 0) break;
    if (rx_.feed(static_cast<uint8_t>(b))) handle_frame();
  }
  if (!commanded_) step_lock(Cmd::None);

  // Belt and braces: the relay also needs the raw key line, so a key turned
  // off energises nothing even before the debouncer or the interlock react.
  // (The key also breaks the firing circuit in hardware; see the wiring guide.)
  const bool relay = lock_.relay() && key_raw_;
  hal_.write(Line::Relay, relay);
  const State s = lock_.state();
  hal_.write(Line::ArmedLamp, s == State::Armed || s == State::Countdown || s == State::Firing);

  uint8_t f = 0;
  if (key_.state()) f |= kFlagKey;
  if (continuity_.state()) f |= kFlagContinuity;
  if (relay) f |= kFlagRelay;
  if (tc_.fault()) f |= kFlagTcFault;
  if (hx_.fault()) f |= kFlagLoadCellFault;
  if (lock_.heartbeat_ok(ms_)) f |= kFlagHeartbeat;
  flags_ = f;

  int32_t raw = 0;
  if (hx_.poll(now_us, &raw)) {
    if (tare_left_ > 0) {
      tare_sum_ += raw;
      if (--tare_left_ == 0) {
        const int64_t n = cfg_.tare_samples;
        const int64_t half = tare_sum_ >= 0 ? n / 2 : -(n / 2);
        cal_.zero_offset = static_cast<int32_t>((tare_sum_ + half) / n);
        save_calibration();
        send_hello();
      }
    }
    send_sample(raw);
  }

  if (static_cast<int32_t>(ms_ - next_hello_ms_) >= 0) {
    send_hello();
    next_hello_ms_ += cfg_.hello_period_ms;
  }
}

}  // namespace hotfire

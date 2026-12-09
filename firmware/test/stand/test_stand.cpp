// Native tests for the ESP32 drivers and the stand loop, against the
// pin-level chip models in test/support/fake_hal.h.
//
//   make -C firmware test

#include <math.h>
#include <stdio.h>

#include "calibration.h"
#include "debounce.h"
#include "fake_hal.h"
#include "hx711.h"
#include "max31855.h"
#include "stand.h"

using namespace hotfire;

static int g_failures = 0;
static int g_checks = 0;

#define CHECK(cond)                                                          \
  do {                                                                       \
    ++g_checks;                                                              \
    if (!(cond)) {                                                           \
      ++g_failures;                                                          \
      fprintf(stderr, "%s:%d: CHECK failed: %s\n", __FILE__, __LINE__, #cond); \
    }                                                                        \
  } while (0)

// Run the 1 kHz loop for `ms` milliseconds of simulated time.
static void run(Stand& stand, FakeHal& hal, uint32_t ms) {
  for (uint32_t i = 0; i < ms; ++i) {
    const uint32_t next = hal.t_us + 1000;
    stand.tick();
    if (static_cast<int32_t>(next - hal.t_us) > 0) hal.advance(next - hal.t_us);
  }
}

static void heartbeat(FakeHal& hal, uint16_t seq, Cmd cmd = Cmd::Heartbeat) {
  hal.send_to_device(Command{seq, hal.t_us, static_cast<uint8_t>(cmd)});
}

// ----------------------------------------------------------------- HX711

static void test_hx711_sign_extension() {
  CHECK(Hx711::sign_extend24(0x000000) == 0);
  CHECK(Hx711::sign_extend24(0x7FFFFF) == 8388607);
  CHECK(Hx711::sign_extend24(0x800000) == -8388608);
  CHECK(Hx711::sign_extend24(0xFFFFFF) == -1);
  CHECK(Hx711::sign_extend24(0xFF123456) == 0x123456);  // upper byte ignored
}

static void test_hx711_reads_bit_exact() {
  FakeHal hal;
  const int32_t values[] = {84210, -1234567, 8388607, -8388608, 0, -1};
  int idx = 0;
  hal.hx_value = [&](uint32_t) { return values[idx % 6]; };
  Hx711 hx(hal);
  hx.begin(0);
  int got_n = 0;
  bool all_match = true;
  for (uint32_t ms = 0; ms < 200 && got_n < 6; ++ms) {
    int32_t raw = 0;
    if (hx.poll(hal.t_us, &raw)) {
      if (raw != values[idx % 6]) all_match = false;
      ++idx;
      ++got_n;
    }
    hal.advance(1000);
  }
  CHECK(got_n == 6 && all_match);
  CHECK(hal.hx_powerdowns == 0);       // no SCK pulse stretched past 60 us
  CHECK(hal.unprotected_pulses == 0);  // every pulse inside a critical section
  CHECK(hal.critical_depth == 0);
  CHECK(!hx.fault());
}

static void test_hx711_timeout_and_recovery() {
  FakeHal hal;
  Hx711 hx(hal);
  hx.begin(0);
  int32_t raw;
  for (int ms = 0; ms < 50; ++ms) { hx.poll(hal.t_us, &raw); hal.advance(1000); }
  CHECK(!hx.fault());
  hal.hx_present = false;  // unplug (the last conversion was < 12.5 ms ago)
  for (int ms = 0; ms < 85; ++ms) { hx.poll(hal.t_us, &raw); hal.advance(1000); }
  CHECK(!hx.fault());  // within 100 ms of the last conversion
  for (int ms = 0; ms < 30; ++ms) { hx.poll(hal.t_us, &raw); hal.advance(1000); }
  CHECK(hx.fault());
  hal.hx_present = true;  // plug back in
  bool read = false;
  for (int ms = 0; ms < 30; ++ms) { read |= hx.poll(hal.t_us, &raw); hal.advance(1000); }
  CHECK(read && !hx.fault());
}

static void test_hx711_dout_stuck_low() {
  FakeHal hal;
  Hx711 hx(hal);
  hx.begin(0);
  int32_t raw;
  for (int ms = 0; ms < 40; ++ms) { hx.poll(hal.t_us, &raw); hal.advance(1000); }
  hal.hx_dout_stuck_low = true;  // reads as "ready" every tick, value 0
  int accepted = 0;
  for (int ms = 0; ms < 10; ++ms) { accepted += hx.poll(hal.t_us, &raw); hal.advance(1000); }
  CHECK(hx.fault());
  CHECK(accepted <= 3);  // at most the early reads before the fault latched
}

// -------------------------------------------------------------- MAX31855

static uint32_t tc_frame(uint32_t tc14, uint32_t internal12, uint32_t faults) {
  uint32_t f = (tc14 & 0x3FFFu) << 18 | (internal12 & 0xFFFu) << 4 | (faults & 7u);
  if (faults) f |= 1u << 16;
  return f;
}

static void test_max31855_datasheet_table() {
  // Maxim MAX31855 datasheet Table 2 (thermocouple) and Table 4 (internal).
  struct { uint32_t bits; int16_t q; } tc[] = {
      {0x1900, 6400},  // +1600.00 C = 01 1001 0000 0000
      {0x0FA0, 4000},  // +1000.00 C
      {0x0193, 403},   // +100.75 C
      {0x0064, 100},   // +25.00 C
      {0x0000, 0},
      {0x3FFF, -1},    // -0.25 C
      {0x3FFC, -4},    // -1.00 C
      {0x3C18, -1000}, // -250.00 C
  };
  bool ok = true;
  for (auto& row : tc) {
    TcReading r = decode_max31855(tc_frame(row.bits, 0x190, 0));
    if (r.temp_q != row.q || r.faults != 0) ok = false;
  }
  CHECK(ok);
  struct { uint32_t bits; int16_t q16; } cj[] = {
      {0x7F0, 2032},   // +127.0000 C
      {0x649, 1609},   // +100.5625 C
      {0x190, 400},    // +25.0000 C
      {0x000, 0},
      {0xFFF, -1},     // -0.0625 C
      {0xFF0, -16},    // -1.0000 C
      {0xEC0, -320},   // -20.0000 C
      {0xC90, -880},   // -55.0000 C
  };
  for (auto& row : cj) {
    TcReading r = decode_max31855(tc_frame(0x64, row.bits, 0));
    if (r.internal_q != row.q16) ok = false;
  }
  CHECK(ok);
  CHECK(decode_max31855(tc_frame(0, 0x190, 1)).faults == kTcOpen);
  CHECK(decode_max31855(tc_frame(0, 0x190, 2)).faults == kTcShortGnd);
  CHECK(decode_max31855(tc_frame(0, 0x190, 4)).faults == kTcShortVcc);
  CHECK(decode_max31855(0).faults == kTcNoResponse);
  CHECK(decode_max31855(1u << 16).faults == (kTcOpen | kTcNoResponse) ||
        decode_max31855(1u << 16).faults == kTcOpen);
}

static void test_max31855_fault_needs_three_frames() {
  FakeHal hal;
  bool open = false;
  hal.tc_frame = [&](uint32_t) { return open ? tc_frame(0, 0x190, 1) : tc_frame(0x64, 0x190, 0); };
  Max31855 tc(hal);
  uint32_t t = 0;
  for (int i = 0; i < 3; ++i, t += 100000) tc.poll(t);
  CHECK(tc.temp_q() == 100 && !tc.fault() && hal.tc_reads == 3);
  CHECK(!tc.poll(t - 50000));  // too soon: no new transaction
  open = true;
  tc.poll(t); t += 100000;
  tc.poll(t); t += 100000;
  CHECK(!tc.fault() && tc.temp_q() == 100);  // two glitches are ignored, temp held
  tc.poll(t); t += 100000;
  CHECK(tc.fault() && tc.last_faults() == kTcOpen);
  open = false;
  tc.poll(t);
  CHECK(!tc.fault());
}

// --------------------------------------------------------- debounce, NVS

static void test_debouncer() {
  Debouncer key(50, 0);
  CHECK(!key.update(true, 0));
  CHECK(!key.update(true, 49));
  CHECK(key.update(true, 50));
  CHECK(!key.update(false, 51));  // off acts immediately
  CHECK(!key.update(true, 60));
  CHECK(!key.update(false, 70));  // bounce restarts the on-delay
  CHECK(!key.update(true, 80));
  CHECK(!key.update(true, 129));
  CHECK(key.update(true, 130));
}

static void test_calibration_record() {
  uint8_t rec[kCalibrationRecordSize];
  Calibration in{4287.5f, -83950}, out{};
  CHECK(pack_calibration(in, rec) == kCalibrationRecordSize);
  CHECK(unpack_calibration(rec, sizeof rec, &out));
  CHECK(out.counts_per_newton == 4287.5f && out.zero_offset == -83950);
  rec[6] ^= 0x01;  // flip one bit of the slope
  CHECK(!unpack_calibration(rec, sizeof rec, &out));
  CHECK(!unpack_calibration(rec, sizeof rec - 1, &out));
  CHECK(calibration_valid(-1021.25f, 0));
  CHECK(!calibration_valid(0.0f, 0));
  CHECK(!calibration_valid(NAN, 0));
  CHECK(!calibration_valid(INFINITY, 0));
  CHECK(!calibration_valid(4300.0f, 1 << 23));
}

// ------------------------------------------------------------ stand loop

static void test_boot_hello_and_sample_rate() {
  FakeHal hal;
  Stand stand(hal);
  stand.begin();
  run(stand, hal, 3000);
  Received r = parse(hal.tx);
  CHECK(r.errors == 0);
  CHECK(r.hellos.size() == 3);  // boot, 1 s, 2 s
  CHECK(r.hellos[0].protocol == kProtocolVersion && r.hellos[0].sample_hz == 80);
  CHECK(r.hellos[0].counts_per_newton == 4302.0f);
  CHECK(r.samples.size() >= 238 && r.samples.size() <= 240);  // 80 SPS
  bool seq_ok = true;
  for (size_t i = 1; i < r.samples.size(); ++i) {
    if (static_cast<uint16_t>(r.samples[i].seq - r.samples[i - 1].seq) == 0) seq_ok = false;
  }
  CHECK(seq_ok);
  CHECK(r.samples.back().load_raw == 84210 && r.samples.back().temp_q == 72);
  CHECK(r.samples.back().state == 0 && (r.samples.back().flags & kFlagKey) == 0);
  CHECK(!hal.relay && !hal.lamp && hal.hx_powerdowns == 0);
}

static void test_full_firing_sequence() {
  FakeHal hal;
  Stand stand(hal);
  stand.begin();
  uint16_t seq = 1;
  run(stand, hal, 500);
  hal.key = true;
  // Heartbeats every 200 ms for 9 s; ARM at 1 s, FIRE at 2 s.
  bool lamp_when_armed = false;
  for (int k = 0; k < 45; ++k) {
    if (k == 5) heartbeat(hal, seq++, Cmd::Arm);
    else if (k == 10) heartbeat(hal, seq++, Cmd::Fire);
    else heartbeat(hal, seq++);
    run(stand, hal, 200);
    if (stand.state() == State::Armed) lamp_when_armed = hal.lamp;
  }
  Received r = parse(hal.tx);
  CHECK(r.events.size() == 4);
  if (r.events.size() == 4) {
    CHECK(r.events[0].to_state == 1 && r.events[0].reason == 1);  // ARMED_OK
    CHECK(r.events[1].to_state == 2 && r.events[1].reason == 17);  // FIRE_CMD
    CHECK(r.events[2].to_state == 3 && r.events[2].reason == 8);   // COUNTDOWN_DONE
    CHECK(r.events[3].to_state == 0 && r.events[3].reason == 9);   // FIRE_COMPLETE
    const uint32_t countdown_us = r.events[2].t_us - r.events[1].t_us;
    CHECK(countdown_us >= 2999000 && countdown_us <= 3001000);
  }
  // Relay energised for the 1.5 s fire pulse, give or take one tick.
  CHECK(hal.relay_on_us >= 1499000 && hal.relay_on_us <= 1502000);
  CHECK(lamp_when_armed && !hal.lamp && !hal.relay);
  size_t relay_samples = 0;
  for (const Sample& s : r.samples) relay_samples += (s.flags & kFlagRelay) ? 1 : 0;
  CHECK(relay_samples >= 119 && relay_samples <= 121);
  CHECK((r.samples.back().flags & kFlagHeartbeat) != 0);
}

static void test_key_off_cuts_relay_immediately() {
  FakeHal hal;
  StandConfig cfg;
  cfg.interlock.fire_pulse_ms = 5000;
  Stand stand(hal, cfg);
  stand.begin();
  hal.key = true;
  run(stand, hal, 100);  // past the 50 ms key debounce
  uint16_t seq = 1;
  heartbeat(hal, seq++, Cmd::Arm);
  run(stand, hal, 100);
  heartbeat(hal, seq++, Cmd::Fire);
  for (int k = 0; k < 18; ++k) {  // 3.6 s: countdown done, firing
    run(stand, hal, 200);
    heartbeat(hal, seq++);
  }
  CHECK(stand.state() == State::Firing && hal.relay);
  hal.key = false;
  run(stand, hal, 1);
  CHECK(!hal.relay && stand.state() == State::Safe);
  Received r = parse(hal.tx);
  CHECK(!r.events.empty() && r.events.back().reason == 4);  // KEY_OFF
}

static void test_heartbeat_loss_disarms() {
  FakeHal hal;
  Stand stand(hal);
  stand.begin();
  hal.key = true;
  run(stand, hal, 100);
  heartbeat(hal, 1, Cmd::Arm);
  run(stand, hal, 400);
  CHECK(stand.state() == State::Armed);
  run(stand, hal, 200);  // 600 ms without a heartbeat
  CHECK(stand.state() == State::Safe);
  Received r = parse(hal.tx);
  CHECK(r.events.back().reason == 6);  // HEARTBEAT_LOST
}

static void test_loadcell_fault_locks_out() {
  FakeHal hal;
  Stand stand(hal);
  stand.begin();
  hal.key = true;
  run(stand, hal, 100);
  heartbeat(hal, 1, Cmd::Arm);
  run(stand, hal, 100);
  CHECK(stand.state() == State::Armed);
  hal.hx_present = false;
  for (int k = 0; k < 2; ++k) { heartbeat(hal, static_cast<uint16_t>(2 + k)); run(stand, hal, 100); }
  CHECK(stand.state() == State::Lockout);
  CHECK((stand.flags() & kFlagLoadCellFault) != 0);
  heartbeat(hal, 9, Cmd::Tare);
  run(stand, hal, 10);
  Received r = parse(hal.tx);
  CHECK(r.events.back().reason == 16);  // tare refused: not SAFE
  // Fault cleared and key off: back to SAFE.
  hal.hx_present = true;
  hal.key = false;
  run(stand, hal, 100);
  CHECK(stand.state() == State::Safe);
}

static void test_thermocouple_fault_flag() {
  FakeHal hal;
  bool open = false;
  hal.tc_frame = [&](uint32_t) { return open ? tc_frame(0, 0x190, 1) : tc_frame(0x50, 0x190, 0); };
  Stand stand(hal);
  stand.begin();
  run(stand, hal, 500);
  CHECK(parse(hal.tx).samples.back().temp_q == 0x50);
  open = true;
  run(stand, hal, 350);
  CHECK((stand.flags() & kFlagTcFault) != 0 && stand.state() == State::Lockout);
}

static void test_tare_averages_and_persists() {
  FakeHal hal;
  int32_t base = 90000;
  uint32_t n = 0;
  hal.hx_value = [&](uint32_t) { return base + ((n++ % 2) ? 20 : -20); };  // mean 90000
  Stand stand(hal);
  stand.begin();
  run(stand, hal, 300);
  heartbeat(hal, 1, Cmd::Tare);
  run(stand, hal, 600);  // 40 samples at 80 SPS = 500 ms
  CHECK(!stand.taring() && stand.calibration().zero_offset == 90000);
  CHECK(hal.store_writes == 1);
  Received r = parse(hal.tx);
  bool acked = false;
  for (const Hello& h : r.hellos) acked |= h.zero_offset == 90000;
  CHECK(acked);

  // Reboot: the offset comes back from NVS.
  FakeHal hal2;
  hal2.store = hal.store;
  Stand again(hal2);
  again.begin();
  CHECK(again.calibration().zero_offset == 90000);
  CHECK(parse(hal2.tx).hellos.at(0).zero_offset == 90000);
}

static void test_calibrate_command() {
  FakeHal hal;
  Stand stand(hal);
  stand.begin();
  run(stand, hal, 10);
  hal.send_to_device(Calibrate{1, 0, 4287.5f, 83950});
  run(stand, hal, 2);
  CHECK(stand.calibration().counts_per_newton == 4287.5f);
  CHECK(stand.calibration().zero_offset == 83950);
  Received r = parse(hal.tx);
  CHECK(r.hellos.size() == 2 && r.hellos[1].counts_per_newton == 4287.5f);

  hal.send_to_device(Calibrate{2, 0, NAN, 0});
  run(stand, hal, 2);
  r = parse(hal.tx);
  CHECK(r.events.size() == 1 && r.events[0].reason == 18);  // REFUSED_VALUE
  CHECK(stand.calibration().counts_per_newton == 4287.5f);

  hal.key = true;
  run(stand, hal, 100);
  heartbeat(hal, 3, Cmd::Arm);
  run(stand, hal, 10);
  hal.send_to_device(Calibrate{4, 0, 1000.0f, 0});
  run(stand, hal, 2);
  r = parse(hal.tx);
  CHECK(r.events.back().reason == 16);  // REFUSED_STATE while armed
  CHECK(stand.calibration().counts_per_newton == 4287.5f);

  // A corrupt NVS record falls back to the defaults.
  FakeHal hal2;
  hal2.store = hal.store;
  hal2.store[7] ^= 0x10;
  Stand fresh(hal2);
  fresh.begin();
  CHECK(fresh.calibration().counts_per_newton == 4302.0f);
}

static void test_survives_micros_wrap() {
  FakeHal hal;
  hal.t_us = 0xFFFFFFFFu - 2000000u;  // two seconds before micros() wraps
  Stand stand(hal);
  stand.begin();
  hal.key = true;
  uint16_t seq = 1;
  run(stand, hal, 100);
  heartbeat(hal, seq++, Cmd::Arm);
  for (int k = 0; k < 25; ++k) { run(stand, hal, 200); heartbeat(hal, seq++); }  // 5 s
  Received r = parse(hal.tx);
  CHECK(stand.state() == State::Armed);  // no spurious timeout across the wrap
  CHECK(r.samples.size() >= 405 && r.hellos.size() >= 6);
}

static void test_garbage_on_the_link() {
  FakeHal hal;
  Stand stand(hal);
  stand.begin();
  for (int i = 0; i < 500; ++i) hal.rx.push_back(static_cast<uint8_t>((i * 37) & 0xFF));
  run(stand, hal, 50);
  CHECK(stand.state() == State::Safe && stand.rx_errors() > 0);
  CHECK(hal.rx.empty());
}

int main() {
  printf("hotfire firmware drivers and stand loop: native tests\n");
  test_hx711_sign_extension();
  test_hx711_reads_bit_exact();
  test_hx711_timeout_and_recovery();
  test_hx711_dout_stuck_low();
  test_max31855_datasheet_table();
  test_max31855_fault_needs_three_frames();
  test_debouncer();
  test_calibration_record();
  test_boot_hello_and_sample_rate();
  test_full_firing_sequence();
  test_key_off_cuts_relay_immediately();
  test_heartbeat_loss_disarms();
  test_loadcell_fault_locks_out();
  test_thermocouple_fault_flag();
  test_tare_averages_and_persists();
  test_calibrate_command();
  test_survives_micros_wrap();
  test_garbage_on_the_link();
  printf("%d checks, %d failures\n", g_checks, g_failures);
  return g_failures == 0 ? 0 : 1;
}

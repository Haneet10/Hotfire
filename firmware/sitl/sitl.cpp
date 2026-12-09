// Firmware in the loop: the real Stand code, on a simulated bench.
//
// Runs exactly the drivers, interlock and protocol that ship to the ESP32
// against pin-level chip models (test/support/fake_hal.h) plus a small motor
// model, scripts an operator session (key on, heartbeats, ARM, FIRE, key
// off) and writes every byte the board sent to a raw capture. The Python
// side then decodes and analyses that capture like one from real hardware:
//
//   make -C firmware sitl && firmware/build/sitl run.bin && hotfire analyze run.bin
//
// Motor model: a trapezoidal BATES-like thrust curve (rise, slightly
// progressive plateau, tail-off) lit 220 ms after the relay closes. It is a
// pipeline check, not ballistics; the physics lives in hotfire/ballistics.py.

#include <math.h>
#include <stdio.h>
#include <stdlib.h>

#include "fake_hal.h"
#include "stand.h"

using namespace hotfire;

namespace {

constexpr double kCountsPerNewton = 4302.0;
constexpr int32_t kZero = 84210;
constexpr double kIgnitionDelay = 0.22;

// Thrust (N) at time tb after ignition.
double thrust(double tb) {
  if (tb < 0.0) return 0.0;
  if (tb < 0.06) return 125.0 * tb / 0.06;                     // ignition rise
  if (tb < 1.10) return 125.0 + 15.0 * (tb - 0.06) / 1.04;    // progressive plateau
  if (tb < 1.40) return 140.0 * (1.0 - (tb - 1.10) / 0.30);   // tail-off
  return 0.0;
}

// Total impulse of the model (closed form of the trapezoids above).
double model_impulse() {
  return 0.5 * 125.0 * 0.06 + 0.5 * (125.0 + 140.0) * 1.04 + 0.5 * 140.0 * 0.30;
}

// Deterministic Gaussian noise (Box-Muller on an LCG) so runs are repeatable.
struct Noise {
  uint64_t s = 0x5eed;
  double uniform() {
    s = s * 6364136223846793005ull + 1442695040888963407ull;
    return (static_cast<double>(s >> 11) + 0.5) / 9007199254740992.0;
  }
  double gauss() { return sqrt(-2.0 * log(uniform())) * cos(6.283185307179586 * uniform()); }
};

uint32_t tc_frame(double temp_c) {
  const int32_t q = static_cast<int32_t>(lround(temp_c * 4.0));
  const uint32_t tc14 = static_cast<uint32_t>(q) & 0x3FFFu;
  return tc14 << 18 | (0x190u << 4);  // cold junction 25 C, no faults
}

}  // namespace

int main(int argc, char** argv) {
  if (argc != 2) {
    fprintf(stderr, "usage: sitl <capture.bin>\n");
    return 2;
  }
  FakeHal hal;
  Noise noise;
  double fire_s = -1.0;  // when the relay first closed
  auto now_s = [&] { return hal.t_us / 1e6; };
  hal.hx_value = [&](uint32_t) {
    const double tb = fire_s < 0.0 ? -1.0 : now_s() - fire_s - kIgnitionDelay;
    const double f = thrust(tb) * (1.0 + 0.015 * noise.gauss());
    return static_cast<int32_t>(lround(kZero + f * kCountsPerNewton + 40.0 * noise.gauss()));
  };
  double case_c = 18.0;
  hal.tc_frame = [&](uint32_t) { return tc_frame(case_c); };

  StandConfig cfg;
  cfg.default_calibration = Calibration{static_cast<float>(kCountsPerNewton), kZero};
  Stand stand(hal, cfg);
  stand.begin();

  uint16_t seq = 1;
  double key_off_at = 1e9;
  const uint32_t end_ms = 14000;
  for (uint32_t ms = 0; ms < end_ms; ++ms) {
    const double t = ms / 1000.0;
    hal.key = t >= 1.0 && t < key_off_at;
    Cmd cmd = Cmd::None;
    if (ms == 2000) cmd = Cmd::Arm;
    else if (ms == 3000) cmd = Cmd::Fire;
    else if (ms >= 500 && ms % 200 == 100) cmd = Cmd::Heartbeat;
    if (cmd != Cmd::None) hal.send_to_device(Command{seq++, hal.t_us, static_cast<uint8_t>(cmd)});

    const uint32_t next = hal.t_us + 1000;
    stand.tick();
    if (hal.relay && fire_s < 0.0) fire_s = now_s();
    if (fire_s >= 0.0 && stand.state() == State::Safe && key_off_at > 1e8) key_off_at = t + 1.0;
    // Case heating: driven while the motor burns, slow cooling afterwards.
    const double tb = fire_s < 0.0 ? -1.0 : t - fire_s - kIgnitionDelay;
    case_c += 0.001 * (thrust(tb) * 0.35 - (case_c - 18.0) / 60.0);
    if (static_cast<int32_t>(next - hal.t_us) > 0) hal.advance(next - hal.t_us);
  }

  FILE* f = fopen(argv[1], "wb");
  if (!f || fwrite(hal.tx.data(), 1, hal.tx.size(), f) != hal.tx.size()) {
    fprintf(stderr, "sitl: cannot write %s\n", argv[1]);
    return 1;
  }
  fclose(f);
  const Received r = parse(hal.tx);
  fprintf(stderr,
          "sitl: %zu bytes, %zu samples, %zu events, relay %.3f s, model impulse %.2f N*s\n",
          hal.tx.size(), r.samples.size(), r.events.size(), hal.relay_on_us / 1e6,
          model_impulse());
  printf("%.4f\n", model_impulse());
  return 0;
}

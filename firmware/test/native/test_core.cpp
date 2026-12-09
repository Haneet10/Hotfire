// Native (host) tests for the firmware core. Replays the golden vectors that
// the Python reference generates, so the C++ port cannot drift from it.
//
//   make -C firmware test        (g++ or clang++, with ASan + UBSan)

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <fstream>
#include <sstream>
#include <string>
#include <vector>

#include "interlock.h"
#include "protocol.h"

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

#ifndef GOLDEN_DIR
#define GOLDEN_DIR "../tests/golden"
#endif

static std::vector<uint8_t> unhex(const std::string& s) {
  std::vector<uint8_t> out;
  for (size_t i = 0; i + 1 < s.size(); i += 2) {
    out.push_back(static_cast<uint8_t>(strtoul(s.substr(i, 2).c_str(), nullptr, 16)));
  }
  return out;
}

static void test_crc_and_cobs() {
  const char* check = "123456789";
  CHECK(crc16_ccitt(reinterpret_cast<const uint8_t*>(check), 9) == 0x29B1);

  const uint8_t in[] = {0x11, 0x22, 0x00, 0x33};
  const uint8_t expect[] = {0x03, 0x11, 0x22, 0x02, 0x33};
  uint8_t out[16];
  CHECK(cobs_encode(in, 4, out) == 5 && memcmp(out, expect, 5) == 0);
  uint8_t back[16];
  CHECK(cobs_decode(out, 5, back, sizeof back) == 4 && memcmp(back, in, 4) == 0);

  // 254 non-zero bytes need a 0xFF block plus a trailing code byte.
  uint8_t big[254];
  for (int i = 0; i < 254; ++i) big[i] = static_cast<uint8_t>(i + 1);
  uint8_t enc[300];
  size_t n = cobs_encode(big, 254, enc);
  CHECK(n == 256 && enc[0] == 0xFF && enc[255] == 0x01);
  uint8_t dec[300];
  CHECK(cobs_decode(enc, n, dec, sizeof dec) == 254 && memcmp(dec, big, 254) == 0);

  const uint8_t truncated[] = {0x05, 0x11, 0x22};
  CHECK(cobs_decode(truncated, 3, dec, sizeof dec) == 0);
}

static void test_layout_pinned() {
  // Field layout pinned against hand-picked values (see hotfire/golden.py).
  Sample s{517, 6012500, 671002, 77, 3, kFlagKey | kFlagRelay | kFlagHeartbeat};
  uint8_t p[kMaxPayload];
  CHECK(write_payload(s, p) == 15);
  CHECK(p[0] == 0x02 && p[1] == 0x05 && p[2] == 0x02);
  Sample r{};
  CHECK(read_payload(p, 15, &r));
  CHECK(r.load_raw == 671002 && r.temp_q == 77 && r.state == 3 && r.flags == 0x25);
  CHECK(!read_payload(p, 14, &r));  // wrong length
  Event e{};
  CHECK(!read_payload(p, 15, &e));  // wrong type

  Hello h{1, 0, 1, 80, 4302.0f, 84210};
  CHECK(write_payload(h, p) == 18);
  Hello hb{};
  CHECK(read_payload(p, 18, &hb) && hb.counts_per_newton == 4302.0f && hb.zero_offset == 84210);
}

template <typename T>
static bool reencode(const std::vector<uint8_t>& payload, std::vector<uint8_t>* out) {
  T f{};
  if (!read_payload(payload.data(), payload.size(), &f)) return false;
  uint8_t buf[kMaxPayload];
  size_t n = write_payload(f, buf);
  out->assign(buf, buf + n);
  return true;
}

static void test_golden_frames() {
  std::ifstream in(GOLDEN_DIR "/frames.txt");
  CHECK(in.good());
  std::string line;
  int count = 0;
  while (std::getline(in, line)) {
    if (line.empty() || line[0] == '#') continue;
    std::istringstream ss(line);
    std::string name, payload_hex, wire_hex;
    ss >> name >> payload_hex >> wire_hex;
    std::vector<uint8_t> payload = unhex(payload_hex), wire = unhex(wire_hex);

    uint8_t out[kMaxWire];
    size_t n = frame_payload(payload.data(), payload.size(), out);
    bool same_wire = n == wire.size() && memcmp(out, wire.data(), n) == 0;
    if (!same_wire) fprintf(stderr, "  golden frame %s: encoding differs\n", name.c_str());
    CHECK(same_wire);

    FrameDecoder dec;
    int ready = 0;
    for (uint8_t b : wire) ready += dec.feed(b) ? 1 : 0;
    CHECK(ready == 1 && dec.length() == payload.size() &&
          memcmp(dec.payload(), payload.data(), payload.size()) == 0);

    std::vector<uint8_t> round;
    bool ok = false;
    switch (static_cast<FrameType>(payload[0])) {
      case FrameType::Hello: ok = reencode<Hello>(payload, &round); break;
      case FrameType::Sample: ok = reencode<Sample>(payload, &round); break;
      case FrameType::Event: ok = reencode<Event>(payload, &round); break;
      case FrameType::Command: ok = reencode<Command>(payload, &round); break;
      case FrameType::Calibrate: ok = reencode<Calibrate>(payload, &round); break;
    }
    CHECK(ok && round == payload);
    ++count;
  }
  CHECK(count >= 12);
  printf("  %d golden frames\n", count);
}

static void test_decoder_resync() {
  uint8_t stream[256];
  size_t len = 0;
  Command c{7, 1000, static_cast<uint8_t>(Cmd::Arm)};
  len += encode(c, stream + len);
  stream[2] ^= 0x40;  // corrupt the first frame
  c.seq = 8;
  len += encode(c, stream + len);
  FrameDecoder dec;
  int ready = 0;
  Command got{};
  for (size_t i = 0; i < len; ++i) {
    if (dec.feed(stream[i])) {
      ++ready;
      CHECK(read_payload(dec.payload(), dec.length(), &got));
    }
  }
  CHECK(ready == 1 && got.seq == 8 && dec.errors() == 1);
}

static void test_golden_interlock() {
  std::ifstream in(GOLDEN_DIR "/interlock.txt");
  CHECK(in.good());
  std::string line, scenario;
  Interlock lock;
  int steps = 0, scenarios = 0, mismatches = 0;
  while (std::getline(in, line)) {
    if (line.empty() || line[0] == '#') continue;
    if (line.compare(0, 9, "scenario ") == 0) {
      scenario = line.substr(9);
      lock = Interlock();
      ++scenarios;
      continue;
    }
    std::istringstream ss(line);
    unsigned now, key, cont, fault, cmd, state, relay, n;
    ss >> now >> key >> cont >> fault >> cmd >> state >> relay >> n;
    Transition tr{};
    int got = lock.step(InterlockInputs{now, key != 0, cont != 0, fault != 0, static_cast<Cmd>(cmd)}, &tr);
    bool ok = got == static_cast<int>(n) && static_cast<unsigned>(lock.state()) == state &&
              static_cast<unsigned>(lock.relay()) == relay;
    if (ok && n == 1) {
      unsigned src, dst, reason;
      ss >> src >> dst >> reason;
      ok = static_cast<unsigned>(tr.src) == src && static_cast<unsigned>(tr.dst) == dst &&
           static_cast<unsigned>(tr.reason) == reason;
    }
    if (!ok && mismatches++ < 5) {
      fprintf(stderr, "  interlock %s @ %u ms: C++ state %u, expected %u\n", scenario.c_str(), now,
              static_cast<unsigned>(lock.state()), state);
    }
    CHECK(ok);
    ++steps;
  }
  printf("  %d interlock steps in %d scenarios\n", steps, scenarios);
  CHECK(steps > 1000);
}

static void test_heartbeat_wraps_with_millis() {
  // millis() rolls over after 49.7 days; timing must survive it.
  Interlock lock;
  Transition tr{};
  const uint32_t t0 = 0xFFFFFF00u;
  CHECK(lock.step({t0, true, true, false, Cmd::Arm}, &tr) == 1 && lock.state() == State::Armed);
  CHECK(lock.step({t0 + 400, true, true, false, Cmd::None}, &tr) == 0);  // wrapped, 400 ms later
  CHECK(lock.state() == State::Armed);
  CHECK(lock.step({t0 + 501, true, true, false, Cmd::None}, &tr) == 1);
  CHECK(tr.reason == Reason::HeartbeatLost);
}

int main() {
  printf("hotfire firmware core: native tests\n");
  test_crc_and_cobs();
  test_layout_pinned();
  test_golden_frames();
  test_decoder_resync();
  test_golden_interlock();
  test_heartbeat_wraps_with_millis();
  printf("%d checks, %d failures\n", g_checks, g_failures);
  return g_failures == 0 ? 0 : 1;
}

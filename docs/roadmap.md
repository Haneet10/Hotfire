# Roadmap

Hotfire is built in daily parts. Each day lands working, tested code on `main`.

## Hotfire — from 2026-12-08

- [x] **Day 1 — Core model and simulator.** Wire protocol (COBS framing, CRC-16/CCITT, little-endian frames), ignition-interlock reference state machine, KNSB/BATES internal-ballistics model, hardware-free simulated stand that emits byte-exact frames, NFPA 1125 burn analysis (impulse, burn time, class, designation, Isp), `hotfire` CLI (`motor`, `sim`, `decode`, `analyze`), pytest suite and CI.
- [x] **Day 2a — Firmware core.** Hardware-independent C++ protocol and interlock (`firmware/lib/hotfire_core`), no heap, `millis()`-wrap safe, with native ASan/UBSan tests that replay the Python golden vectors (`tests/golden/`) so the two implementations cannot drift.
- [x] **Day 2b — ESP32 firmware.** PlatformIO project: HX711 driver (80 SPS, not-ready timeout fault), MAX31855 SPI driver with fault bits, relay and continuity sense behind a hardware arm key, 1 kHz control loop, periodic HELLO, SAMPLE/EVENT transmit, command receive, tare and calibration stored in NVS; `pio run` build in CI. Also: pin-level HX711/MAX31855 models for native tests and a firmware-in-the-loop run whose capture the Python analyser checks.
- [x] **Day 3a — Live ingest.** `hotfire record`: serial ingest with port auto-detect, reconnect and a session folder (raw `.bin`, CSV, JSON metadata, burn summary); `hotfire ports`; two-point load-cell calibration wizard (`hotfire calibrate`) over a new CALIBRATE frame.
- [x] **Day 3b — Bridge and live simulator.** An interactive simulated stand that obeys ARM / FIRE / ABORT / TARE like the board; `hotfire serve` WebSocket bridge that streams the real board or that simulator to browsers and relays their commands (heartbeat ownership, one controller at a time).
- [x] **Day 4 — Live dashboard.** Instrument-panel web app on GitHub Pages: live thrust trace, case temperature, interlock panel with key / continuity / heartbeat lamps, guarded ARM and FIRE flow, an in-browser port of the simulated stand so the demo works with no hardware, Web Serial connection to a real board.
- [x] **Day 5 — Post-fire report.** Load a capture, thrust curve with burn window, class and Isp, measured-vs-predicted overlay from the ballistics model, RASP `.eng` export for OpenRocket / RockSim, print-ready report sheet. (`hotfire report`, `hotfire/report.py`, the console's Report view; the browser and Python write byte-identical `.eng` files.)
- [x] **Day 6 — Hardware guide.** Wiring diagram drawn for the project, bill of materials, load-cell mounting and calibration guide, range-safety checklist; dashboard phone layout and accessibility pass. (The console's Build view and `docs/hardware.md`, generated from `web/src/wiring.ts` and checked against `pins.h`; load-cell sizing calculator; axe-core clean in both themes at 375 and 1440 px.)
- [ ] **Day 7 — Polish.** README screenshots, usage guide, validation write-up against published thrust curves, release.

# Hotfire

**A data-acquisition system for static-firing small rocket motors: ESP32 firmware, a safety interlock, serial ingest and burn analysis, with a simulated test stand so all of it runs without hardware.**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/hero-dark.svg">
  <img alt="Thrust curve of a simulated KNSB H127 static fire with burn window, impulse, case temperature and the interlock timeline" src="assets/hero-light.svg">
</picture>

A static fire bolts a motor to a load cell and records its thrust curve. That curve
gives the real impulse, motor class and specific impulse, so it is the only honest
way to qualify a home-built motor before it flies. Hotfire is the full chain:

| Layer | What it does |
| --- | --- |
| **Firmware** (`firmware/`) | ESP32 (PlatformIO, Arduino core) reads an HX711 load cell at 80 SPS and a MAX31855 thermocouple, runs the ignition interlock in a 1 kHz loop and keeps its calibration in flash. Everything above the pins is plain C++ with no heap, tested natively in CI against pin-level chip models. |
| **Interlock** | The relay closes only after a physical key, a host ARM command, igniter continuity, a fresh heartbeat and a countdown. Any doubt drops it to SAFE. |
| **Protocol** | Compact binary frames, COBS-delimited and CRC-16 checked, that survive a noisy USB link next to a burning motor. |
| **Simulator** | A byte-exact stand-in for the board: it runs the same interlock and lights a motor whose thrust comes from an internal-ballistics model. |
| **Ingest** | `hotfire record` finds the board, survives unplugs and resets, and writes a session folder (raw bytes, CSV, metadata, burn summary). `hotfire calibrate` runs a two-point load-cell calibration and stores it on the board. |
| **Analysis** | NFPA 1125 burn time, total impulse, class and designation (`H127`), Isp, ignition delay and noise floor. |

## Quick start

```bash
git clone https://github.com/Haneet10/Hotfire && cd Hotfire
pip install -e .
hotfire sim                 # simulate a static fire, save the raw serial capture, print the report
```

```
  HOTFIRE  simulated static fire, KNSB 38 mm 2-grain BATES
  ------------------------------------------------------------
       ▆▇▇▇▇▇▇▇▇▇▇███████████████████████████▇▇█▇▂
  6.21 s              thrust vs time (5 % window)            7.56 s

  Designation               H127  7 % into the H class
  Total impulse        171.1 N·s
  Average thrust         127.1 N
  Peak thrust            137.5 N  0.82 s after start
  Burn time              1.346 s  5 % of peak to 5 % of peak
  Specific impulse       114.1 s
  Ignition delay          214 ms  relay close to 5 %
  Peak case temp         73.0 °C
  Noise floor            0.009 N  rms, baseline +0.000 N
  Samples                   1086  80.0 Hz

  Interlock
    2.000 s  SAFE -> ARMED (armed ok)
    3.000 s  ARMED -> COUNTDOWN (fire cmd)
    6.000 s  COUNTDOWN -> FIRING (countdown done)
    7.500 s  FIRING -> SAFE (fire complete)
```

Record a test into a session folder (the simulator here; drop `--sim` with the board plugged in):

```bash
hotfire record --sim --name first-light   # streams in real time; --speed 0 for instant
```

```
  HOTFIRE  recording from simulated stand (KNSB 38 mm 2-grain BATES)
  Ctrl+C stops and saves. Raw bytes are flushed to disk 4 times a second.

    13.5 s  SAFE           0.0 N  peak  137.5 N    72.9 °C    80 Hz

  saved  sessions/2026-12-09_204107_first-light/
  raw.bin  20,998 bytes, 1,104 frames
  data.csv 1,086 samples
  burn     H127  171.1 N·s, 1.35 s
```

More commands:

```bash
hotfire ports                       # list serial ports, and which one auto-detect picks
hotfire calibrate --mass 2.0        # two-point load-cell calibration with a 2 kg reference, stored on the board
hotfire motor --throat 5.5          # predict pressure and thrust for a different nozzle throat (mm)
hotfire decode hotfire-sim.bin      # raw serial capture -> calibrated CSV (events kept as comments)
hotfire analyze test.csv --prop-mass 153   # analyse any capture or CSV, with Isp from propellant mass
```

The CSV has `t_s, thrust_N, temp_C, state, key, continuity, relay, raw`, so data
from another stand works too: only `t_s` and `thrust_N` are required.

## Project status

Built in daily parts; see [docs/roadmap.md](docs/roadmap.md). Done: the protocol,
interlock, simulator, analysis and CLI; the ESP32 firmware (drivers, 1 kHz stand
loop, flash calibration); live recording and calibration from the host. Next: a
WebSocket bridge, a live instrument-panel dashboard on GitHub Pages, a post-fire
report, and a hardware guide.

## For engineers

**Simulated motor.** The thrust curve comes from integrating the chamber mass
balance, `d(P_c V)/dt = R T0 (ρ_p A_b r − P_c A_t / c*)`, with Saint-Robert burn
rate (Nakka's piecewise KNSB table), BATES grain geometry and the ideal thrust
coefficient. It reproduces the ignition rise, the BATES plateau and the tail-off.
Checks: mass conservation within 0.5 %, the closed form `I = C_F c* m_p` with
fixed C_F within 0.5 %, mid-burn pressure against the equilibrium
`(ρ_p a c* K_n)^(1/(1−n))` within 3 %, and isentropic-table values for the nozzle.

**Analysis.** Burn time between the 5 %-of-peak crossings, trapezoidal impulse with
interpolated end points, tare removed from the quiet pre-fire window. A triangular
pulse is reduced exactly (99.75 N·s), and the full pipeline recovers the model's
true impulse within 1 % at 80 SPS, or within 3 % with 40 corrupted bytes in the capture.

**Interlock.** A pure state machine (SAFE, ARMED, COUNTDOWN, FIRING, LOCKOUT),
written once in Python as the reference and once in C++ for the ESP32. Both replay
2 596 golden steps (scripted cases plus seeded random walks through every state) in
CI, under AddressSanitizer and UBSan on the C++ side. A randomised test checks that
the relay can never close without the key, can never close outside FIRING, and never
stays closed longer than the fire pulse. Timers are safe across the `millis()` wrap.

**Firmware.** `firmware/src/main.cpp` is only board glue implementing a small
`Hal` interface; the drivers and the stand loop sit above it. The HX711 is
bit-banged with interrupts off (a clock pulse stretched past 60 µs powers the chip
down) and is declared faulty after 100 ms without a conversion, or when "ready"
arrives impossibly fast (DOUT shorted low). The MAX31855 frame is decoded per the
datasheet, checked against its own temperature tables, and a fault latches only
after three bad frames in a row. The relay needs the interlock in FIRING *and* the
raw key line, so turning the key off acts within one tick. Native tests run that
code against a pin-level HX711 model (bits shifted per clock edge, power-down
timing) and a firmware-in-the-loop run (`firmware/sitl/`) fires a motor through the
real stand code; its capture goes through the Python analyser in CI and matches
the motor model's impulse within 1 %.

**Calibration.** Two points: empty stand (zero offset) and a known mass
(slope = Δcounts / (m g₀)). Averaging 240 samples per point puts each mean at
about 1/15 of the single-sample noise; the wizard reports resolution, noise and
slope uncertainty, sends the result in a CALIBRATE frame, and checks the board's
acknowledging HELLO bit for bit.

**Protocol.** `COBS(type, seq, t_us, body, CRC-16/CCITT)` + `0x00`, little-endian.
Sequence numbers expose dropped frames; HELLO repeats every second so a late host
still gets the calibration. Full spec in [docs/protocol.md](docs/protocol.md).

Method, sensor models, limitations and references: [docs/method.md](docs/method.md).

### Development

```bash
pip install -e ".[dev]"
pytest                       # Python tests (includes the firmware-in-the-loop check)
make -C firmware test        # C++ tests (ASan + UBSan): golden vectors, drivers, stand loop
make -C firmware sitl && firmware/build/sitl run.bin && hotfire analyze run.bin
pio run -d firmware          # build the ESP32 image (pio run -d firmware -t upload to flash)
python -m hotfire.golden     # regenerate golden vectors after a deliberate protocol/interlock change
python scripts/render_readme.py   # redraw the README figure from the pipeline
```

## Safety

Static fires involve energetic materials. Follow your local laws and a recognised
safety code (NAR, Tripoli, or your university team's procedures), keep a safe
distance, and never rely on software alone: the hardware key switch in the
igniter circuit is mandatory in this design.

## License

MIT

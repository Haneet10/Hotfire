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
| **Firmware** (`firmware/`) | ESP32 reads an HX711 load cell at 80 SPS and a MAX31855 thermocouple, and runs the ignition interlock. The core (protocol + interlock) is plain C++ with no heap, tested natively in CI. |
| **Interlock** | The relay closes only after a physical key, a host ARM command, igniter continuity, a fresh heartbeat and a countdown. Any doubt drops it to SAFE. |
| **Protocol** | Compact binary frames, COBS-delimited and CRC-16 checked, that survive a noisy USB link next to a burning motor. |
| **Simulator** | A byte-exact stand-in for the board: it runs the same interlock and lights a motor whose thrust comes from an internal-ballistics model. |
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

More commands:

```bash
hotfire motor --throat 5.5          # predict pressure and thrust for a different nozzle throat (mm)
hotfire decode hotfire-sim.bin      # raw serial capture -> calibrated CSV (events kept as comments)
hotfire analyze test.csv --prop-mass 153   # analyse any capture or CSV, with Isp from propellant mass
```

The CSV has `t_s, thrust_N, temp_C, state, key, continuity, relay, raw`, so data
from another stand works too: only `t_s` and `thrust_N` are required.

## Project status

Built in daily parts; see [docs/roadmap.md](docs/roadmap.md). Done: the protocol,
interlock, simulator, analysis and CLI, and the firmware core. Next: the ESP32
drivers (HX711, MAX31855, relay, NVS calibration), then live serial ingest, a live
instrument-panel dashboard on GitHub Pages, a post-fire report, and a hardware guide.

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

**Protocol.** `COBS(type, seq, t_us, body, CRC-16/CCITT)` + `0x00`, little-endian.
Sequence numbers expose dropped frames; HELLO repeats every second so a late host
still gets the calibration. Full spec in [docs/protocol.md](docs/protocol.md).

Method, sensor models, limitations and references: [docs/method.md](docs/method.md).

### Development

```bash
pip install -e ".[dev]"
pytest                       # Python tests
make -C firmware test        # C++ core tests (ASan + UBSan) against the golden vectors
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

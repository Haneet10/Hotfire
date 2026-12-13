# Hotfire

**A data-acquisition system for static-firing small rocket motors: ESP32 firmware, a safety interlock, serial ingest and burn analysis, with a simulated test stand so all of it runs without hardware.**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/hero-dark.svg">
  <img alt="Thrust curve of a simulated KNSB H127 static fire with burn window, impulse, case temperature and the interlock timeline" src="assets/hero-light.svg">
</picture>

**Live console: [haneet10.github.io/Hotfire](https://haneet10.github.io/Hotfire/)**. Press
*Run the demo fire* and a simulated stand in your browser arms, counts down and fires an H-class
motor through the same interlock and wire protocol as the real board.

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
| **Bridge** | `hotfire serve` streams the board (or an interactive simulated stand) to browsers over WebSocket, with one controller at a time, heartbeat ownership and origin checks. |
| **Dashboard** (`web/`) | Instrument-panel console on GitHub Pages: live thrust and case temperature, interlock lamps, guarded ARM / FIRE, burn report. Runs the stand in the browser, or connects to the bridge or to a board over Web Serial. |
| **Analysis** | NFPA 1125 burn time, total impulse, class and designation (`H127`), Isp, ignition delay and noise floor. |
| **Report** | `hotfire report` and the console's Report view: the ballistics model laid over the measured curve, a printable data sheet, and a RASP `.eng` thrust curve for OpenRocket and RockSim. |
| **Hardware** | The console's Build view and [docs/hardware.md](docs/hardware.md): a schematic drawn for the project, bill of materials, load-cell mount, sizing and calibration, and a range-safety checklist. |
| **Validation** | `hotfire validate` and the console's Validation view: eight certified motors measured through the stand within 0.1 % of their certified impulse, and the ballistics model against two real static fires ([docs/validation.md](docs/validation.md)). |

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

### The dashboard

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/dashboard-dark.png">
  <img alt="Hotfire console after a simulated static fire: thrust trace with the burn window shaded, case temperature rising, interlock back to SAFE, H127 burn report and the event log" src="assets/dashboard-light.png">
</picture>

Open the [live console](https://haneet10.github.io/Hotfire/) and choose a source:

* **Simulated stand** (default): the stand runs in the tab. Turn the key, arm, lift the cover
  and hold *Fire*; reload the motor and connect a fresh igniter between shots. Unplug the
  thermocouple to see a lockout.
* **Bridge**: run `hotfire serve` next to the board (or `hotfire serve --sim`), then open
  `https://haneet10.github.io/Hotfire/?bridge=ws://localhost:8765`. Several browsers can watch;
  one controls.
* **USB**: Chrome or Edge talk to the board directly through Web Serial.

Keyboard: `Esc` aborts from anywhere, `Space`/`Enter` held on *Fire* fires, `T` switches theme.
The console sends the heartbeat the board needs to stay armed, so closing or backgrounding
the tab disarms the stand within half a second.

### The post-fire report

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/report-dark.png">
  <img alt="Static-fire report sheet for an H127: designation and impulse-class ladder, six key figures, the measured thrust curve with the ballistics model dashed over it, the residual between them, and the measured-vs-model table" src="assets/report-light.png">
</picture>

After a burn, *Open the full report* (or the **Report** tab) turns it into a one-page data sheet.
Drop in any `.bin` or `.csv` capture, or open the sample H127. The sheet shows the designation
on an impulse-class ladder, the thrust curve with the model dashed over it and the residual
between them, the interlock sequence and data quality. **.eng** downloads the thrust curve for
OpenRocket (*Preferences > Thrust curves*, add the folder) or RockSim; **Print** gives the sheet
alone on paper or PDF. The same report from the command line:

```bash
hotfire report hotfire-sim.bin      # report + model comparison, writes hotfire-sim.eng next to it
```

```
  Measured vs predicted  KNSB 38 mm 2-grain BATES
  Total impulse          171.1  vs    170.8 N·s   +0.2 %
  Average thrust         127.1  vs    127.8 N     -0.5 %
  Peak thrust            137.5  vs    135.0 N     +1.9 %
  Burn time              1.346  vs    1.337 s     +0.6 %
  Curve deviation          1.2 %  rms of average thrust, model shifted +7 ms to fit

  wrote hotfire-sim.eng  Hotfire-H127, 32 points, 171.1 N·s (-0.00 % vs the full record)
```

Use `--no-model` for a motor that is not one of the presets, `--points` to change the curve
size (default 32, the classic RASP limit) and `--name` for the motor name in the file.

### Build the stand

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/build-dark.png">
  <img alt="The console's Build view: the stand's schematic with the relay-drive net traced from GPIO 26 through R2 to the MOSFET, the isolated 12 V firing loop in orange, and a contents rail for wiring, parts, load cell and range safety" src="assets/build-light.png">
</picture>

The **Build** tab is the hardware guide: the full schematic (point at a signal and its net
lights up with its row in the pin table), a bill of materials with the reason for each part,
the load-cell mount drawn in side elevation, a sizing calculator that turns capacity and
mV/V into counts per newton, noise floor and margin over the motor's peak, the calibration
procedure, and a range-safety checklist that stays ticked on your phone at the range and
prints on its own. The same content, as Markdown, is in [docs/hardware.md](docs/hardware.md);
its pin table is generated from the same data and a test checks it against the firmware's
`pins.h`.

### Validation

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/validation-dark.png">
  <img alt="The console's Validation view: a Cesaroni K360's certified thrust curve with the stand's 80 SPS measurement over it, the certified and measured designations side by side, and a ledger of eight certified motors, each within 0.1 % of its certified impulse" src="assets/validation-light.png">
</picture>

Is a number from this stand worth trusting? `hotfire validate` (and the **Validation** tab)
fires eight certified Cesaroni, AeroTech and AMW motors through the measurement chain, using
their published thrust curves as the true thrust and a load cell sized for each. Every one
comes back within 0.1 % of its certified curve's impulse and 0.6 % of the number on its
label. A Cesaroni 1281K360 reads J367: it is certified 0.08 % above the K line, and the
console says so rather than hiding it.

The second half sets the ballistics model against two measured static fires of an MIT Rocket
Team O-class motor (published with openMotor). Fitted to one firing, the model predicts the
other, with a nozzle that doubles the chamber pressure, within about 11 %: as close as
openMotor gets, and wrong in the same direction.

```
  Cesaroni K360                  100kg      J367  1279.3Ns    -0.07%    -0.13%    +1.96%  pass  class edge
  Cesaroni K400                  100kg      K398  1593.8Ns    -0.04%    -0.20%    -0.40%  pass
  ...
  8 of 8 pass   worst impulse error -0.10 %
```

More commands:

```bash
hotfire ports                       # list serial ports, and which one auto-detect picks
hotfire calibrate --mass 2.0        # two-point load-cell calibration with a 2 kg reference, stored on the board
hotfire calibrate --sim --mass 2    # the same wizard against the interactive simulated stand
hotfire serve                       # WebSocket bridge for the dashboard (--sim for the simulated stand)
hotfire motor --throat 5.5          # predict pressure and thrust for a different nozzle throat (mm)
hotfire decode hotfire-sim.bin      # raw serial capture -> calibrated CSV (events kept as comments)
hotfire analyze test.csv --prop-mass 153   # analyse any capture or CSV, with Isp from propellant mass
hotfire validate                    # the stand and the model against published motor data
```

The step-by-step guide, from the browser demo to calibrating and firing a real stand, is
[docs/usage.md](docs/usage.md).

The CSV has `t_s, thrust_N, temp_C, state, key, continuity, relay, raw`, so data
from another stand works too: only `t_s` and `thrust_N` are required.

## Project status

**1.0.0** ([release notes](CHANGELOG.md)). Built in daily parts; see
[docs/roadmap.md](docs/roadmap.md): the protocol, interlock, simulator, analysis and CLI; the
ESP32 firmware (drivers, 1 kHz stand loop, flash calibration); live recording and calibration
from the host; the WebSocket bridge and an interactive simulated stand; the live console; the
post-fire report with model comparison and RASP export; the hardware guide; and validation
against certified motors and measured static fires.

## For engineers

**Validation.** Certified `.eng` curves (RocketPy's copies of the makers' thrustcurve.org
data) drive the simulated stand through `SimulatedStand(curve=...)`; each motor gets the
smallest standard S-beam with 2× margin, at the HX711's ratiometric counts/N. Tolerances:
impulse within 1 % of the curve and 1.5 % of the label, average thrust within 1 % of the
curve, burn time within 2 %, class letter equal except within 1 % of a class edge. For the
model, the MIT motors use openMotor's published propellant (a = 1.467·10⁻⁵ m/s/Paⁿ,
n = 0.382), geometry and nozzle efficiency, plus the 15° divergence loss; the c* efficiency
(0.981) is the only fitted number. Tables, sources and the discussion of the remaining
error in [docs/validation.md](docs/validation.md).

**Post-fire report.** The model is aligned on the 5 % rise and then nudged ±40 ms by least
squares to absorb load-cell lag; the `.eng` curve is thinned with Ramer-Douglas-Peucker to
32 points while keeping impulse within 1 %. The browser and Python implementations are
checked against each other on the same capture, down to a byte-identical `.eng`. Details and
checks in [docs/method.md](docs/method.md#post-fire-report-hotfirereportpy-websrcreportts).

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

**Dashboard.** The browser carries TypeScript ports of the protocol, the interlock and the
stand. They are not trusted on their own: the protocol port re-encodes every golden frame
byte for byte, the interlock port replays the same 2 596 golden steps as the firmware, and the
burn analysis reproduces the Python report on the same capture to six decimals. The motor's
thrust and pressure curves are exported from the Python ballistics model
(`python -m hotfire.webdata`), so there is one physics model, and a test fails if the export
is stale. Motion is deliberately calm: the strip chart glides on a display clock, axes ease to
new ranges, text refreshes four times a second, nothing blinks, and the countdown is a smooth
arc with whole-second numerals.

**Hardware.** The firing loop shares no copper with the logic: the relay, a PC817
opto-isolator and the key's second pole are the only links, and the key's first pole is in
series with the relay contact, so no software state can fire with the key out. A 4.7 kΩ sense
branch bypasses both switches and passes about 2.3 mA through the igniter for the continuity
check. Load-cell sizing uses the HX711's ratiometric full scale (counts/N = 2²⁴ · gain · S /
F_cap, independent of excitation) and its 90 nV rms input noise; the simulated stand's 4 302
counts/N and 40-count noise correspond to a 100 kg cell at 1.96 mV/V, and a test holds them
to that. Details in [docs/hardware.md](docs/hardware.md).

**Bridge.** The bridge forwards the board's bytes untouched, so the dashboard decodes a bridge,
a USB port and its own simulator with one code path. It never generates heartbeats: if the
controlling tab freezes, the board's own timeout disarms it. Browser frames must decode to
COMMAND or CALIBRATE to be relayed, and only from the controller. Message list in
[docs/protocol.md](docs/protocol.md#websocket-bridge-hotfire-serve).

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
python -m hotfire.webdata    # re-export motor curves and fixtures for the dashboard
cd web && npm ci && npm test && npm run dev   # dashboard: tests, then http://localhost:5173
cd web && npm run wiring     # redraw assets/wiring-*.svg and the tables in docs/hardware.md
```

## Safety

Static fires involve energetic materials. Follow your local laws and a recognised
safety code (NAR, Tripoli, or your university team's procedures), keep a safe
distance, and never rely on software alone: the hardware key switch in the
igniter circuit is mandatory in this design. The range-safety checklist in
[docs/hardware.md](docs/hardware.md#range-safety-checklist) is a starting point for
your own procedure, not a replacement for it.

## License

MIT

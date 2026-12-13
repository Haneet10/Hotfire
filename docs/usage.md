# Usage guide

From a first look to a real static fire, in the order you will need it. Every step works
without hardware first, so you can rehearse the whole day at a desk.

* [1. Try it in the browser](#1-try-it-in-the-browser) (no install)
* [2. Install the command line](#2-install-the-command-line)
* [3. Rehearse a fire on the simulator](#3-rehearse-a-fire-on-the-simulator)
* [4. Build and flash the stand](#4-build-and-flash-the-stand)
* [5. Calibrate the load cell](#5-calibrate-the-load-cell)
* [6. The day of the fire](#6-the-day-of-the-fire)
* [7. After the fire: report and OpenRocket](#7-after-the-fire-report-and-openrocket)
* [8. Check the numbers](#8-check-the-numbers)
* [Troubleshooting](#troubleshooting)

## 1. Try it in the browser

Open the [live console](https://haneet10.github.io/Hotfire/) and press **Run the demo fire**.
A simulated stand in the tab turns the key, arms, counts down and fires an H-class motor
through the same interlock and wire protocol as the real board. Then:

* **Fire it yourself.** Turn the key, press *Arm*, lift the cover and hold *Fire* until the
  countdown ends. `Esc` aborts from anywhere. Reload the motor and connect a fresh igniter
  between shots; unplug the thermocouple to see a lockout.
* **Report** turns the burn into a data sheet with the model laid over it, a `.eng` file and
  a print layout. *Sample* opens a recorded H127.
* **Build** is the hardware guide: schematic, parts, load-cell sizing and the range checklist.
* **Validation** shows eight certified motors measured through the stand and the model
  against two real static fires.

## 2. Install the command line

Python 3.11 or newer:

```bash
git clone https://github.com/Haneet10/Hotfire && cd Hotfire
pip install -e ".[serial]"      # pyserial is only needed for a real board
hotfire --version
```

Every command prints units and explains its errors; `hotfire <command> --help` lists the
options.

## 3. Rehearse a fire on the simulator

```bash
hotfire sim                          # simulated fire -> hotfire-sim.bin and a burn report
hotfire record --sim --name rehearsal   # the real recorder, fed by the simulator, in real time
hotfire serve --sim                  # bridge for the console: open the URL it prints
```

`hotfire serve --sim` runs an interactive simulated stand behind a WebSocket. Open
`https://haneet10.github.io/Hotfire/?bridge=ws://localhost:8765` and the console drives it
exactly as it would drive the board. Open the same URL in a second browser to watch: one
tab controls, the others follow.

## 4. Build and flash the stand

The parts, wiring and mounting are in the console's **Build** view and in
[hardware.md](hardware.md). Size the load cell with the calculator there (2× the expected
peak thrust is the usual rule). Then flash the ESP32 with PlatformIO:

```bash
pio run -d firmware -t upload        # build and flash over USB
hotfire ports                        # the board should be listed and picked by auto-detect
```

On boot the board sends a HELLO frame once a second with its calibration; `hotfire ports`
and the console's link indicator show it.

## 5. Calibrate the load cell

With the thrust plate mounted and nothing on it, and a known mass to hand (a 2 kg
dumbbell plate weighed on a kitchen scale is fine for a small motor):

```bash
hotfire calibrate --mass 2.0
```

The wizard averages the empty stand, asks you to hang the mass, averages again, then
reports the resolution, noise and slope uncertainty and stores the calibration in the
board's flash. It survives power cycles; repeat it whenever the stand is rebuilt. Rehearse
it first with `hotfire calibrate --sim --mass 2`.

## 6. The day of the fire

Work from the **Range safety** checklist in the Build view (it keeps its ticks on your
phone). The key switch in the igniter loop is the safety, not the software.

1. At the stand: motor mounted, igniter **not** connected, key **out**.
2. At the laptop, start the recorder and the bridge:

   ```bash
   hotfire record --name h127-first-fire   # writes sessions/<date>_h127-first-fire/
   ```

   or `hotfire serve` and the console's *Bridge* source to watch and fire from a browser.
   (The recorder and the bridge both need the serial port; use one or the other.)
3. Connect the igniter, clear the range, insert the key. The continuity lamp should light.
4. *Arm*, lift the cover, hold *Fire*. The console sends the heartbeat the board needs to
   stay armed: closing or backgrounding the tab disarms the stand within half a second.
5. After burnout the stand returns to SAFE on its own. Remove the key before approaching.

`Ctrl+C` stops `hotfire record` and saves. The session folder has the raw bytes
(`raw.bin`), a calibrated `data.csv`, `session.json` and the burn summary.

## 7. After the fire: report and OpenRocket

```bash
hotfire report sessions/<date>_h127-first-fire/raw.bin
```

prints the reduction (impulse, class, Isp) and the comparison with the ballistics model,
and writes a RASP `.eng` thrust curve next to the capture. In the console, drop the `.bin`
or `.csv` on the **Report** view for the data sheet, then *Print* or *.eng*.

To fly the measured curve in OpenRocket: *Preferences > Thrust curves*, add the folder with
the `.eng`, restart, and pick the motor (manufacturer "Hotfire") in the motor selector.
RockSim reads the same file.

For a motor that is not one of the presets, add `--no-model` and give the propellant mass
for Isp: `hotfire report raw.bin --no-model --prop-mass 153`.

## 8. Check the numbers

```bash
hotfire validate
```

fires eight certified commercial motors through the simulated measurement chain and checks
the result against their labels, then sets the ballistics model against two measured static
fires. Method and results: [validation.md](validation.md).

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `hotfire ports` lists nothing | USB cable is charge-only, or the CP210x/CH340 driver is missing. Try another cable; on macOS and Windows install the driver for the board's USB chip. |
| The board is found but no data arrives | Wrong baud or another program holds the port. Close the Arduino serial monitor or a running `hotfire record`. |
| Arm is refused | The interlock gives the reason in the event log: key out, no igniter continuity, heartbeat stale, or a sensor fault (LOCKOUT until cleared). |
| Thrust reads negative or drifts | Re-tare before the fire; a drift of more than a few counts per minute means the cell is warming or the mount is creeping. |
| `no burn found` in the report | The thrust never rose ten times above the noise floor: wrong file, or the calibration slope is off by a large factor. |
| The console's *USB* source will not connect | Web Serial needs Chrome or Edge on desktop over HTTPS (the Pages site) or `localhost`. Use the bridge otherwise. |

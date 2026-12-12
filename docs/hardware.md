# Hardware guide

How to build the stand the firmware expects: wiring, parts, the load-cell mount,
calibration and a range-safety checklist. The same material, with a traceable
schematic, a load-cell sizing calculator and a tickable checklist, is on the
console's **Build** view: <https://haneet10.github.io/Hotfire/#hardware>.

> Static fires involve energetic materials. Making propellant and firing research
> motors is regulated in many places (in Canada, by NRCan's Explosives Regulatory
> Division). Work under a club or university program with a range safety officer.

## Wiring

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/wiring-dark.svg">
  <img alt="Stand wiring: ESP32 to HX711 and load cell, MAX31855 and thermocouple, relay driver, key switch, and the isolated 12 V firing loop with fuse, key, relay contact, igniter and opto-isolated continuity sense" src="../assets/wiring-light.svg">
</picture>

Two circuits share no copper:

* **Logic**, powered from the laptop's USB. The ESP32 reads the HX711 and MAX31855,
  drives the relay coil through a logic-level MOSFET and lights the ARMED lamp.
* **Firing loop**, on its own 12 V battery: fuse F1, the arm key's first pole SW1a and
  the relay contact K1 in series with the igniter. Either switch open means no current.

Three things cross the gap, and each is isolating: the relay (coil on one side, contact
on the other), the PC817 opto-isolator (continuity sense) and the key's second pole SW1b,
which tells the firmware the key is in. The sense branch, R1 and the opto LED, bypasses
SW1a and K1, so about (12 − 1.2) V / 4.7 kΩ ≈ 2.3 mA flows through the igniter while
the relay is open: enough to light the opto, far below an e-match's no-fire current.

R3 (100 kΩ) holds the MOSFET gate low while the ESP32 boots and its pins float, and the
relay pin, GPIO 26, is not a strapping pin, so nothing glitches the relay at power-up.

### Pin map

The table below is generated from `web/src/wiring.ts` (`npm run wiring` in `web/`), and a
test fails if a GPIO there disagrees with `firmware/include/pins.h`.

<!-- pins:start -->
| GPIO | Signal | Goes to | Notes |
| --- | --- | --- | --- |
| 16 | Load cell data | U2 HX711 · DT | Low when a conversion is ready (80 SPS: RATE pin high). |
| 17 | Load cell clock | U2 HX711 · SCK | 25 pulses per read selects channel A, gain 128. Held high > 60 µs powers it down. |
| 18 | Thermocouple clock | U3 MAX31855 · SCK | VSPI, 4 MHz, mode 0. |
| 19 | Thermocouple data | U3 MAX31855 · SO | 32-bit frame with open, short-to-GND and short-to-VCC fault bits. |
| 4 | Thermocouple select | U3 MAX31855 · CS | Low starts a read; 10 reads a second is plenty for a case temperature. |
| 32 | Arm key sense | SW1b to GND | Internal pull-up. The key’s other pole breaks the firing loop itself. |
| 26 | Relay drive | R2 → Q1 gate | Logic-level MOSFET; R3 holds the gate low through reset and boot. |
| 33 | Igniter continuity | U4 opto · collector | Internal pull-up; the opto pulls it low while about 2 mA flows through the igniter. |
| 27 | Armed lamp | R4 → D2 → GND | Lit in ARMED, COUNTDOWN and FIRING. |
<!-- pins:end -->

## Bill of materials

<!-- bom:start -->
| Ref | Part | Spec | Qty | Why |
| --- | --- | --- | ---: | --- |
| U1 | ESP32-DevKitC (WROOM-32) | USB to laptop, 921 600 baud | 1 | Runs the 1 kHz loop and the interlock; powered from the laptop, so the logic shares no ground with the firing battery. |
| U2 | HX711 load-cell amplifier with separate VCC / VDD | VCC 5 V, VDD 3.3 V, RATE high (80 SPS) | 1 | 24-bit bridge ADC. The VDD pin keeps its logic at 3.3 V for the ESP32. |
| LC1 | S-beam load cell | 100 kg, 2 mV/V, M12 both ends | 1 | About 7× the H-class peak, which leaves room for a pressure spike and for bigger motors. See the sizing calculator. |
| U3 | MAX31855K breakout | 3.3 V, type K, 0.25 °C steps | 1 | Cold-junction compensated thermocouple reader with fault detection. |
| TC1 | Type K thermocouple, exposed tip | −50 to 400 °C, glass-fibre lead | 1 | Hose-clamped to the motor case to see how hot the casing gets. |
| K1 | Relay, 5 V coil | Contact rated ≥ 10 A at 30 V DC | 1 | The only thing that closes the firing loop. Its contact is isolated from the coil. |
| Q1 | N-channel logic-level MOSFET | e.g. IRLZ44N or AO3400, V_GS(th) < 2 V | 1 | Switches the relay coil from a 3.3 V pin. |
| D1 | Flyback diode 1N4007 | Across K1 coil | 1 | Catches the coil’s turn-off spike before it reaches Q1. |
| R2, R3 | Resistors | 100 Ω gate, 100 kΩ gate pull-down | 2 | R3 keeps the relay off while the ESP32 boots and its pins float. |
| SW1 | Two-pole key switch | Key removable only in OFF | 1 | One pole breaks the firing loop in hardware, the other tells the firmware. The key lives in the range officer’s pocket. |
| U4 | Opto-isolator PC817 | CTR ≥ 50 % | 1 | Senses igniter continuity across the isolation gap. |
| R1 | Resistor 4.7 kΩ, 1/2 W | Continuity sense current ≈ 2.3 mA | 1 | Far below the no-fire current of common e-matches; check your igniter’s data sheet. |
| F1 | Blade fuse and holder | 10 A | 1 | A shorted lead blows the fuse rather than the battery wiring. |
| BT1 | 12 V battery | Small sealed lead-acid or 3S LiPo with a disconnect | 1 | Firing power only. Disconnect it to make the stand safe. |
| D2, R4 | Panel LED and 330 Ω resistor | Amber, 5 mm | 1 | ARMED lamp visible from the firing line. |
| J1 | Igniter clips on 15 m twin lead | ≥ 1.0 mm² (18 AWG) | 1 | Long enough to put the firing box at the personnel distance. |
<!-- bom:end -->

## Load-cell mount

The cell must feel only thrust, along its own axis:

1. **Backstop** bolted to a heavy base or staked down. It carries the full thrust.
2. **S-beam cell** threaded into the backstop, loaded along its axis only.
3. **Ball-nose button** on the cell: point contact, so a slightly crooked motor cannot
   put a bending moment into it.
4. **Thrust plate** against the motor's forward closure.
5. **V-block cradles on a linear rail** let the motor slide forward freely: no preload
   on the cell and little friction stealing thrust.
6. **Thermocouple** under a hose clamp on the case, lead routed away from the exhaust.

## Sizing the load cell

The HX711 reads channel A at gain 128 with a full scale of ±0.5 AVDD / 128 over 2²³
counts (Avia HX711 data sheet). The bridge is excited from the same AVDD, so the reading
is ratiometric:

```
counts per newton = 2²⁴ · gain · S / F_cap        S = rated output (V/V), F_cap = capacity (N)
noise floor (N)   = e_n / (S · AVDD / F_cap)      e_n = 90 nV rms at 80 SPS, 50 nV at 10 SPS
```

A 2 mV/V cell at its rated load uses 2 · 128 · 0.002 = 51.2 % of the input range at gain
128, whatever its capacity. For the simulated H motor (135 N peak), a 100 kg, 2 mV/V cell
gives 4 380 counts/N, a 10 mN rms noise floor at 4.3 V AVDD and 7.3× margin over the peak.
The simulated stand uses 4 302 counts/N and 40 counts of ADC noise, which is a 100 kg cell
at 1.96 mV/V (inside the usual ±5 % on 2 mV/V) and just under the data sheet's 45 counts.

Rule of thumb used by the calculator: capacity at least 2× the expected peak (1.5× is the
hard floor: a pressure spike or a hard start must not overload the cell), and the peak at
least 1000× the noise floor so ignition and tail-off are resolved.

## Calibration

1. Power the board and let it warm up for ten minutes.
2. Calibrate in the stand, so the button and plate are part of the load path. For a
   horizontal stand, hang the reference mass over a pulley or stand the rig on end.
3. `hotfire calibrate --mass 10` reads the empty cell, asks for the mass, reads again and
   writes slope and zero offset to the board's flash (CALIBRATE frame, checked bit for bit
   in the board's HELLO).
4. Hang a second, different mass and read it on the console. It should agree within 0.5 %.
5. On the day, with the motor mounted and no igniter, press **Tare**. That only moves the
   zero; the slope stays.

## Range-safety checklist

Based on the [NAR High Power Rocketry Safety Code](https://www.nar.org/?p=74) (ignition
interlock, misfire procedure, minimum distance table) and adapted to a fixed stand. Your
range's own procedure and your range safety officer come first.

<!-- checklist:start -->
**Before the day**

- [ ] Check what your country and range require to make and fire a research motor. Propellant making is licensed in many places (in Canada, by NRCan’s Explosives Regulatory Division). Fire under a club or university program with an RSO.
- [ ] Calibrate the load cell with a known mass and note the slope. `hotfire calibrate` stores it on the board. A slope that moved more than 1 % since last time means something shifted.
- [ ] Dry-run the whole sequence on the bench with a bulb or e-match tester in place of the igniter. Proves the relay, key, continuity sense and abort before any energetics are near.
- [ ] Proof-test the stand with a static load of at least 2× the expected peak thrust.

**Setting up**

- [ ] Clear the area and set the personnel line: at least 30 m (100 ft) for an H motor, upwind. NAR HPR Safety Code minimum personnel distance for up to 640 N·s. More for a first fire.
- [ ] Have a fire extinguisher and a bucket of water at the personnel line.
- [ ] Anchor the stand so it cannot move: weight or stakes rated for several times the peak thrust.
- [ ] Point the nozzle away from people, buildings and dry grass.
- [ ] Leave the firing battery disconnected and the key in the RSO’s pocket.
- [ ] Mount the motor without an igniter, then tare the load cell. The tare should take out the motor’s weight on a vertical stand and any preload on a horizontal one.
- [ ] Clamp the thermocouple to the case and check it reads ambient.

**Arming**

- [ ] Everyone except the person fitting the igniter is behind the line.
- [ ] Fit the igniter last, with the key out and the battery disconnected. The igniter goes in only when the motor is on the stand, as for a rocket on the pad.
- [ ] Walk the firing lead back to the line, then connect the battery.
- [ ] Check the console shows igniter continuity.
- [ ] Announce the fire and get the RSO’s go. Key in, arm, count down out loud.

**After the fire**

- [ ] Key out, battery disconnected before anyone walks forward.
- [ ] Wait for the case to cool; the thermocouple trace shows when it is safe to touch.
- [ ] Save the capture and open the report while the stand is still set up.

**If it does not light**

- [ ] Abort, take the key out and disconnect the battery.
- [ ] Wait at least 60 seconds before anyone approaches. NAR HPR Safety Code, Misfires. Many ranges wait longer for research motors.
- [ ] One person approaches to replace the igniter; everyone else stays behind the line.
<!-- checklist:end -->

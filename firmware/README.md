# Firmware

ESP32 firmware for the Hotfire test stand (PlatformIO, Arduino core).

```bash
pio run -d firmware              # build
pio run -d firmware -t upload    # flash over USB
make -C firmware test            # native tests (ASan + UBSan), no board needed
make -C firmware sitl            # firmware-in-the-loop run on simulated chips
```

## Layout

| Path | What it is |
| --- | --- |
| `lib/hotfire_core/` | Protocol (COBS, CRC-16, frames) and the ignition interlock: a line-for-line port of the Python reference, replayed against `../tests/golden/`. |
| `lib/hotfire_stand/` | Board-independent drivers and the application: `hx711`, `max31855`, `debounce`, `calibration` (versioned, CRC-checked NVS record) and `stand` (the 1 kHz loop). |
| `src/main.cpp` | Board glue only: implements `hotfire::Hal` with Arduino calls and ticks the stand at 1 kHz. |
| `include/pins.h` | ESP32-DevKitC pin map. |
| `test/native/` | Core tests against the golden vectors. |
| `test/stand/` | Driver and stand-loop tests. |
| `test/support/fake_hal.h` | Pin-level chip models: an HX711 that shifts bits per clock edge and powers down on a stretched pulse, a MAX31855 that returns raw frames, a key, continuity loop and relay. |
| `sitl/` | Firmware in the loop: the real stand code fires a modelled motor and writes a raw capture for `hotfire analyze`. |

The image builds in CI with `pio run`: 288 kB of flash (22 %) and 22 kB of RAM (6.7 %)
on an ESP32-WROOM-32.

Nothing above `Hal` includes `Arduino.h`, so every decision the board makes is
exercised on a PC in CI.

## Pins (ESP32-DevKitC)

| Signal | GPIO | Notes |
| --- | --- | --- |
| HX711 DOUT / SCK | 16 / 17 | RATE pin high for 80 SPS |
| MAX31855 SCK / MISO / CS | 18 / 19 / 4 | VSPI, 4 MHz, mode 0 |
| Relay | 26 | through a logic-level MOSFET; stays low through reset |
| Armed lamp | 27 | lit in ARMED, COUNTDOWN, FIRING |
| Key switch | 32 | to GND, internal pull-up; also breaks the firing circuit in hardware |
| Continuity | 33 | opto-isolated sense, low when the igniter loop is closed |

Strapping pins (0, 2, 5, 12, 15) are not used for anything that must hold a
known level at boot.

## Behaviour

* **Loop.** 1 kHz. Each tick reads host bytes, debounces the key (50 ms on,
  instant off) and continuity (20 ms on, 3 ms off), steps the interlock,
  drives the relay and lamp, and sends a SAMPLE per HX711 conversion and a
  HELLO once a second. Time comes from an internal millisecond counter built
  from `micros()` deltas, so nothing glitches at the 71.6-minute wrap.
* **Faults.** HX711: no conversion for 100 ms, or three "ready"s in under half
  a conversion period (DOUT stuck low). MAX31855: three consecutive frames with
  a fault bit, or an all-zero frame. Either fault sends the interlock to
  LOCKOUT and sets its flag in every SAMPLE.
* **Relay.** On only while the interlock is in FIRING *and* the raw key line
  reads on.
* **TARE** (SAFE only): averages the next 40 conversions into a new zero
  offset. **CALIBRATE** (SAFE only): replaces slope and offset after range
  checks. Both are stored in NVS (`hotfire/cal`) and acknowledged with a HELLO;
  refusals come back as EVENTs (`REFUSED_STATE`, `REFUSED_FAULT`,
  `REFUSED_VALUE`).

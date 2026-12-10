# Wire protocol

The ESP32 and the host talk over USB serial (921 600 baud, 8N1) in small
binary frames. The Python implementation is `hotfire/protocol.py`, the C++
one `firmware/lib/hotfire_core/src/protocol.cpp`; both are checked against
`tests/golden/frames.txt`.

## Framing

```
wire    = COBS( payload || crc16_le(payload) ) || 0x00
payload = type:u8  seq:u16  t_us:u32  body...
```

* **COBS** removes every zero byte, so `0x00` always marks the end of a
  frame. A receiver that starts mid-stream, or loses a byte, resynchronises at
  the next zero. Overhead is one byte per 254.
* **CRC-16/CCITT-FALSE**: polynomial `0x1021`, initial value `0xFFFF`, no
  reflection, no final XOR. Check value: `crc("123456789") = 0x29B1`.
* **Little-endian** integers, IEEE-754 `binary32` floats.
* `seq` counts every device frame (wraps at 65 536), so the host can count
  dropped frames. `t_us` is the device clock in microseconds (wraps every
  71.6 minutes); the host unwraps both.

## Frame types

| Type | Name | Direction | Body | Size |
| --- | --- | --- | --- | --- |
| `0x01` | HELLO | device → host | `protocol:u8 sample_hz:u16 counts_per_newton:f32 zero_offset:i32` | 18 B |
| `0x02` | SAMPLE | device → host | `load_raw:i32 temp_q:i16 state:u8 flags:u8` | 15 B |
| `0x03` | EVENT | device → host | `from_state:u8 to_state:u8 reason:u8` | 10 B |
| `0x10` | COMMAND | host → device | `command:u8` | 8 B |
| `0x11` | CALIBRATE | host → device | `counts_per_newton:f32 zero_offset:i32` | 15 B |

HELLO is sent on boot and then once a second, so a host that connects late
still gets the load-cell calibration. SAMPLE goes out once per HX711
conversion (80 Hz). `load_raw` is the signed 24-bit HX711 count; thrust is
`(load_raw - zero_offset) / counts_per_newton`. `temp_q` is the MAX31855
reading in quarter degrees Celsius, its native resolution.

At 80 Hz a SAMPLE costs 18 wire bytes, about 1.4 kB/s: 1.6 % of a 921 600
baud link, which leaves plenty of headroom for a faster ADC later.

### Flags (SAMPLE)

| Bit | Name | Meaning |
| --- | --- | --- |
| `0x01` | KEY | physical arm key switch is on |
| `0x02` | CONTINUITY | igniter continuity loop is closed |
| `0x04` | RELAY | ignition relay is energised |
| `0x08` | TC_FAULT | thermocouple open or shorted |
| `0x10` | LOADCELL_FAULT | HX711 stopped answering |
| `0x20` | HEARTBEAT | host heartbeat is fresh |

### Commands (COMMAND)

`1` ARM, `2` DISARM, `3` FIRE, `4` ABORT, `5` TARE, `6` HEARTBEAT. Every
command counts as a heartbeat; the host sends HEARTBEAT every 200 ms.

TARE (SAFE only) averages the next 40 conversions into a new zero offset.

### Calibration (CALIBRATE)

Replaces the load-cell slope and zero offset (SAFE only). The device checks
that the slope is finite with `1 ≤ |counts_per_newton| ≤ 10⁶` (negative is
allowed, for a cell loaded in compression) and that the offset is inside the
24-bit range, stores both in flash, and answers with a HELLO carrying the new
values. TARE answers the same way when it finishes. A refusal is an EVENT
with `from_state == to_state`: `REFUSED_STATE` when not SAFE, `REFUSED_FAULT`
for a TARE with the load cell faulted, `REFUSED_VALUE` for out-of-range
numbers.

## Interlock

States: `0` SAFE, `1` ARMED, `2` COUNTDOWN, `3` FIRING, `4` LOCKOUT. The
relay is energised only in FIRING.

```mermaid
stateDiagram-v2
    [*] --> SAFE
    SAFE --> ARMED: ARM (key on, continuity, no fault)
    ARMED --> COUNTDOWN: FIRE
    COUNTDOWN --> FIRING: countdown elapsed
    FIRING --> SAFE: fire pulse complete
    ARMED --> SAFE: disarm, key off, abort, heartbeat or continuity lost, timeout
    COUNTDOWN --> SAFE: disarm, key off, abort, heartbeat or continuity lost
    FIRING --> SAFE: key off, abort
    SAFE --> LOCKOUT: sensor fault
    ARMED --> LOCKOUT: sensor fault
    COUNTDOWN --> LOCKOUT: sensor fault
    FIRING --> LOCKOUT: sensor fault
    LOCKOUT --> SAFE: fault cleared and key off
```

| Timer | Default |
| --- | --- |
| Heartbeat timeout | 500 ms |
| Countdown | 3 000 ms |
| Fire pulse | 1 500 ms |
| Arm timeout | 60 000 ms |

After any return to SAFE, and after LOCKOUT, the key must be seen off before
the stand can be armed again, so one key turn can never fire twice.

### Event reasons

| Code | Reason | Code | Reason |
| --- | --- | --- | --- |
| 1 | ARMED_OK | 10 | SENSOR_FAULT |
| 2 | DISARM_CMD | 11 | FAULT_CLEARED |
| 3 | ABORT_CMD | 12 | REFUSED_KEY |
| 4 | KEY_OFF | 13 | REFUSED_CONTINUITY |
| 5 | CONTINUITY_LOST | 14 | REFUSED_FAULT |
| 6 | HEARTBEAT_LOST | 15 | REFUSED_KEY_CYCLE |
| 7 | ARM_TIMEOUT | 16 | REFUSED_STATE |
| 8 | COUNTDOWN_DONE | 17 | FIRE_CMD |
| 9 | FIRE_COMPLETE | 18 | REFUSED_VALUE |

An EVENT with `from_state == to_state` is a refused request.

## WebSocket bridge (`hotfire serve`)

`hotfire serve` owns the serial port (or, with `--sim`, an interactive simulated
stand) and relays it to browsers at `ws://localhost:8765`. Implementation:
`hotfire/serve.py`; the dashboard side is `web/src/sources.ts`.

**Binary messages** carry the wire protocol unchanged. Board to browser: every byte
the board sent, in arrival order (chunk boundaries are arbitrary; decode with a
stream decoder). A new client also gets the latest HELLO immediately. Browser to
board: whole COBS frames (ending in `0x00`) that decode to COMMAND or CALIBRATE;
anything else is refused and never reaches the board.

**Text messages** are JSON.

| Direction | Message | Meaning |
| --- | --- | --- |
| bridge → client | `{"type":"welcome","bridge":1,"you":3,"kind":"simulator"\|"serial","link":"…","stale_s":1.0}` | sent once on connect |
| bridge → client | `{"type":"status","clients":2,"controller":3,"controller_fresh":true,"you":3,"bench":{…}}` | on every change and once a second; `bench` only for the simulator |
| bridge → client | `{"type":"refused","why":"…"}` | a message was not acted on |
| client → bridge | `{"op":"take"}` / `{"op":"release"}` | ask for / give up control |
| client → bridge | `{"op":"bench","key":true,"igniter":true,"thermocouple":false,"reload":true,"load_n":19.6}` | simulator only: the operator's hands (any subset of fields) |

**Rules.** Anyone may watch; one client at a time is the controller and only it may
send frames or touch the bench. The controller keeps control by sending commands
(the dashboard sends HEARTBEAT every 200 ms, which the board needs anyway); after
1 s of silence another client may take over. The bridge never invents heartbeats,
so a frozen tab or dropped network disarms the board through its own 500 ms
heartbeat timeout. It listens on loopback by default and accepts browser
connections only from `https://haneet10.github.io` and local pages
(`http://localhost:*`), because any website can otherwise open a WebSocket to
`localhost`; add others with `--allow-origin`.

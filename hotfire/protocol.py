"""Hotfire serial wire protocol (host side).

Every message between the ESP32 test stand and the host is a small binary
*frame*::

    wire   = COBS(payload || crc16_le(payload)) || 0x00
    payload = type:u8  seq:u16  t_us:u32  body...

* **COBS** (Consistent Overhead Byte Stuffing, Cheshire & Baker 1999) removes
  every ``0x00`` from the frame so a single zero byte can delimit frames. A
  receiver that joins mid-stream or drops a byte resynchronises at the next
  zero, which matters on a noisy USB-serial link next to a rocket motor.
* **CRC-16/CCITT-FALSE** (poly ``0x1021``, init ``0xFFFF``, no reflection,
  check value ``0x29B1`` for ``"123456789"``) rejects corrupted frames.
* All integers are little-endian, matching the ESP32's native byte order.

The same layout is implemented in ``firmware/lib/hotfire_core`` and both
implementations are checked against ``tests/golden/frames.txt``.
The full specification lives in ``docs/protocol.md``.
"""

from __future__ import annotations

import struct
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import IntEnum, IntFlag

PROTOCOL_VERSION = 1
HEADER = struct.Struct("<BHI")  # type, seq, t_us
MAX_PAYLOAD = 64


class FrameType(IntEnum):
    """Message type, the first payload byte."""

    HELLO = 0x01  #: device -> host, sent on boot and on request
    SAMPLE = 0x02  #: device -> host, one per load-cell conversion
    EVENT = 0x03  #: device -> host, interlock state change or refusal
    COMMAND = 0x10  #: host -> device
    CALIBRATE = 0x11  #: host -> device, store a new load-cell calibration


class Flags(IntFlag):
    """Status bits carried in every :class:`Sample`."""

    KEY = 0x01  #: physical arm key switch is ON
    CONTINUITY = 0x02  #: igniter continuity loop closed
    RELAY = 0x04  #: ignition relay energised
    TC_FAULT = 0x08  #: thermocouple open / shorted (MAX31855 fault bit)
    LOADCELL_FAULT = 0x10  #: HX711 stopped answering
    HEARTBEAT = 0x20  #: host heartbeat is fresh


@dataclass(frozen=True, slots=True)
class Hello:
    """Device identification and load-cell calibration."""

    seq: int
    t_us: int
    protocol: int
    sample_hz: int
    counts_per_newton: float
    zero_offset: int

    _BODY = struct.Struct("<BHfi")


@dataclass(frozen=True, slots=True)
class Sample:
    """One synchronous sensor snapshot.

    ``load_raw`` is the signed 24-bit HX711 reading; ``temp_q`` is the
    MAX31855 thermocouple temperature in quarter degrees Celsius (its native
    resolution).
    """

    seq: int
    t_us: int
    load_raw: int
    temp_q: int
    state: int
    flags: Flags

    _BODY = struct.Struct("<ihBB")

    @property
    def temp_c(self) -> float:
        """Thermocouple temperature in degrees Celsius."""
        return self.temp_q / 4.0


@dataclass(frozen=True, slots=True)
class Event:
    """Interlock transition (``from_state != to_state``) or refusal (equal)."""

    seq: int
    t_us: int
    from_state: int
    to_state: int
    reason: int

    _BODY = struct.Struct("<BBB")


@dataclass(frozen=True, slots=True)
class Command:
    """Host request; any command also counts as a heartbeat."""

    seq: int
    t_us: int
    command: int

    _BODY = struct.Struct("<B")


@dataclass(frozen=True, slots=True)
class Calibrate:
    """Host request to store a load-cell calibration in the device's flash.

    Accepted only in SAFE. The device acknowledges with a :class:`Hello`
    carrying the new values, or refuses with an :class:`Event`
    (``REFUSED_STATE`` when not SAFE, ``REFUSED_VALUE`` for a bad slope or
    offset).
    """

    seq: int
    t_us: int
    counts_per_newton: float
    zero_offset: int

    _BODY = struct.Struct("<fi")


Frame = Hello | Sample | Event | Command | Calibrate


class ProtocolError(ValueError):
    """A frame failed COBS decoding, CRC check or length validation."""


# --------------------------------------------------------------------------- CRC


def _make_crc_table() -> tuple[int, ...]:
    table = []
    for byte in range(256):
        crc = byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
        table.append(crc & 0xFFFF)
    return tuple(table)


_CRC_TABLE = _make_crc_table()


def crc16_ccitt(data: bytes, crc: int = 0xFFFF) -> int:
    """CRC-16/CCITT-FALSE of ``data`` (``crc16_ccitt(b"123456789") == 0x29B1``)."""
    for byte in data:
        crc = ((crc << 8) & 0xFFFF) ^ _CRC_TABLE[((crc >> 8) ^ byte) & 0xFF]
    return crc


# -------------------------------------------------------------------------- COBS


def cobs_encode(data: bytes) -> bytes:
    """Encode ``data`` so the result contains no zero bytes."""
    out = bytearray([0])
    code_index = 0
    code = 1
    for byte in data:
        if byte == 0:
            out[code_index] = code
            code_index = len(out)
            out.append(0)
            code = 1
        else:
            out.append(byte)
            code += 1
            if code == 0xFF:
                out[code_index] = code
                code_index = len(out)
                out.append(0)
                code = 1
    out[code_index] = code
    return bytes(out)


def cobs_decode(data: bytes) -> bytes:
    """Invert :func:`cobs_encode`. Raises :class:`ProtocolError` on bad input."""
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        code = data[i]
        if code == 0:
            raise ProtocolError("zero byte inside COBS block")
        end = i + code
        if end > n:
            raise ProtocolError("COBS block runs past end of frame")
        block = data[i + 1 : end]
        if 0 in block:
            raise ProtocolError("zero byte inside COBS block")
        out += block
        i = end
        if code != 0xFF and i < n:
            out.append(0)
    return bytes(out)


# ------------------------------------------------------------------ encode/decode


def _body(frame: Frame) -> tuple[FrameType, bytes]:
    if isinstance(frame, Sample):
        return FrameType.SAMPLE, Sample._BODY.pack(
            frame.load_raw, frame.temp_q, frame.state, int(frame.flags)
        )
    if isinstance(frame, Event):
        return FrameType.EVENT, Event._BODY.pack(frame.from_state, frame.to_state, frame.reason)
    if isinstance(frame, Command):
        return FrameType.COMMAND, Command._BODY.pack(frame.command)
    if isinstance(frame, Calibrate):
        return FrameType.CALIBRATE, Calibrate._BODY.pack(frame.counts_per_newton, frame.zero_offset)
    if isinstance(frame, Hello):
        return FrameType.HELLO, Hello._BODY.pack(
            frame.protocol, frame.sample_hz, frame.counts_per_newton, frame.zero_offset
        )
    raise TypeError(f"not a frame: {frame!r}")  # pragma: no cover


def payload_bytes(frame: Frame) -> bytes:
    """Raw payload (header + body), before CRC and COBS."""
    ftype, body = _body(frame)
    return HEADER.pack(ftype, frame.seq & 0xFFFF, frame.t_us & 0xFFFFFFFF) + body


def encode(frame: Frame) -> bytes:
    """Serialise ``frame`` to wire bytes, including the trailing ``0x00``."""
    payload = payload_bytes(frame)
    return cobs_encode(payload + struct.pack("<H", crc16_ccitt(payload))) + b"\x00"


def decode_payload(payload: bytes) -> Frame:
    """Parse a CRC-checked payload into a frame object."""
    if len(payload) < HEADER.size:
        raise ProtocolError(f"payload too short ({len(payload)} bytes)")
    ftype, seq, t_us = HEADER.unpack_from(payload)
    body = payload[HEADER.size :]
    try:
        if ftype == FrameType.SAMPLE:
            load, temp_q, state, flags = Sample._BODY.unpack(body)
            return Sample(seq, t_us, load, temp_q, state, Flags(flags))
        if ftype == FrameType.EVENT:
            return Event(seq, t_us, *Event._BODY.unpack(body))
        if ftype == FrameType.COMMAND:
            return Command(seq, t_us, *Command._BODY.unpack(body))
        if ftype == FrameType.HELLO:
            return Hello(seq, t_us, *Hello._BODY.unpack(body))
        if ftype == FrameType.CALIBRATE:
            return Calibrate(seq, t_us, *Calibrate._BODY.unpack(body))
    except struct.error as exc:
        raise ProtocolError(f"bad body length for type 0x{ftype:02x}") from exc
    raise ProtocolError(f"unknown frame type 0x{ftype:02x}")


def decode(wire: bytes) -> Frame:
    """Decode one frame (with or without its trailing ``0x00``)."""
    if wire.endswith(b"\x00"):
        wire = wire[:-1]
    raw = cobs_decode(wire)
    if len(raw) < HEADER.size + 2:
        raise ProtocolError("frame too short")
    payload, crc = raw[:-2], struct.unpack("<H", raw[-2:])[0]
    if crc16_ccitt(payload) != crc:
        raise ProtocolError("CRC mismatch")
    return decode_payload(payload)


class StreamDecoder:
    """Incremental decoder for a raw serial byte stream.

    Feed arbitrary chunks with :meth:`feed`; complete frames come out in
    order. Corrupt frames are counted in :attr:`errors` and skipped, and the
    decoder resynchronises on the next ``0x00`` delimiter.
    """

    def __init__(self, max_frame: int = 2 * MAX_PAYLOAD) -> None:
        self._buf = bytearray()
        self._max = max_frame
        self.errors = 0
        self.frames = 0

    def feed(self, chunk: bytes) -> list[Frame]:
        """Consume ``chunk`` and return every frame it completed."""
        out: list[Frame] = []
        for byte in chunk:
            if byte != 0:
                if len(self._buf) < self._max:
                    self._buf.append(byte)
                else:  # runaway frame: drop until next delimiter
                    self._buf.clear()
                    self._buf.append(0xFF)
                continue
            if self._buf:
                try:
                    out.append(decode(bytes(self._buf)))
                    self.frames += 1
                except ProtocolError:
                    self.errors += 1
                self._buf.clear()
        return out


def iter_frames(chunks: Iterable[bytes]) -> Iterator[Frame]:
    """Yield frames from an iterable of byte chunks (file reads, serial reads)."""
    dec = StreamDecoder()
    for chunk in chunks:
        yield from dec.feed(chunk)


class Unwrapper:
    """Extend a wrapping unsigned counter (``t_us``, ``seq``) to a monotonic int."""

    def __init__(self, bits: int) -> None:
        self._mod = 1 << bits
        self._last: int | None = None
        self._offset = 0

    def __call__(self, value: int) -> int:
        if self._last is not None and value < self._last and self._last - value > self._mod // 2:
            self._offset += self._mod
        self._last = value
        return value + self._offset

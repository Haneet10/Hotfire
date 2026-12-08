"""Wire protocol: CRC, COBS, frame round trips and stream resynchronisation."""

import random

import pytest

from hotfire import protocol as proto
from hotfire.golden import golden_frames


def test_crc_check_value() -> None:
    # Catalogue check value for CRC-16/CCITT-FALSE.
    assert proto.crc16_ccitt(b"123456789") == 0x29B1
    assert proto.crc16_ccitt(b"") == 0xFFFF


@pytest.mark.parametrize(
    ("raw", "encoded"),
    [  # Examples from Cheshire & Baker / the COBS Wikipedia article.
        (b"\x00", b"\x01\x01"),
        (b"\x00\x00", b"\x01\x01\x01"),
        (b"\x11\x22\x00\x33", b"\x03\x11\x22\x02\x33"),
        (b"\x11\x22\x33\x44", b"\x05\x11\x22\x33\x44"),
        (b"\x11\x00\x00\x00", b"\x02\x11\x01\x01\x01"),
        (bytes(range(1, 255)), b"\xff" + bytes(range(1, 255)) + b"\x01"),
    ],
)
def test_cobs_vectors(raw: bytes, encoded: bytes) -> None:
    assert proto.cobs_encode(raw) == encoded
    assert proto.cobs_decode(encoded) == raw


def test_cobs_random_round_trip() -> None:
    rng = random.Random(1)
    for _ in range(500):
        data = bytes(rng.choice((0, rng.randrange(256))) for _ in range(rng.randrange(0, 600)))
        enc = proto.cobs_encode(data)
        assert 0 not in enc
        assert proto.cobs_decode(enc) == data


def test_cobs_rejects_truncated_block() -> None:
    with pytest.raises(proto.ProtocolError):
        proto.cobs_decode(b"\x05\x11\x22")


@pytest.mark.parametrize(("name", "frame"), golden_frames())
def test_frame_round_trip(name: str, frame: proto.Frame) -> None:
    wire = proto.encode(frame)
    assert wire.endswith(b"\x00") and 0 not in wire[:-1]
    assert proto.decode(wire) == frame


def test_sample_temperature_units() -> None:
    s = proto.Sample(1, 0, 0, 101, 0, proto.Flags(0))
    assert s.temp_c == pytest.approx(25.25)


def test_corrupted_frame_is_rejected() -> None:
    wire = bytearray(proto.encode(proto.Sample(5, 1000, 1234, 80, 0, proto.Flags.KEY)))
    wire[4] ^= 0x01
    with pytest.raises(proto.ProtocolError, match="CRC"):
        proto.decode(bytes(wire))


def test_unknown_type_is_rejected() -> None:
    payload = proto.HEADER.pack(0x7E, 1, 0)
    wire = proto.cobs_encode(payload + proto.crc16_ccitt(payload).to_bytes(2, "little"))
    with pytest.raises(proto.ProtocolError, match="unknown"):
        proto.decode(wire)


def test_stream_decoder_chunks_and_resync() -> None:
    frames = [proto.Sample(i, i * 12500, i * 100, 80, 0, proto.Flags(0)) for i in range(50)]
    stream = bytearray(b"".join(proto.encode(f) for f in frames))
    # Corrupt one byte in frame 10 and start mid-way through frame 0.
    frame_len = len(proto.encode(frames[0]))
    stream[10 * frame_len + 3] ^= 0xFF
    stream = stream[5:]
    rng = random.Random(3)
    dec = proto.StreamDecoder()
    out: list[proto.Frame] = []
    i = 0
    while i < len(stream):
        n = rng.randrange(1, 40)
        out += dec.feed(bytes(stream[i : i + n]))
        i += n
    seqs = [f.seq for f in out]
    assert seqs == [s for s in range(1, 50) if s != 10]
    assert dec.errors == 2  # the truncated first frame and the corrupted one


def test_stream_decoder_drops_runaway_frames() -> None:
    dec = proto.StreamDecoder(max_frame=32)
    good = proto.encode(proto.Command(1, 0, 6))
    assert dec.feed(b"\x01" * 500 + b"\x00" + good) == [proto.Command(1, 0, 6)]
    assert dec.errors == 1


def test_unwrapper_handles_wrap() -> None:
    u = proto.Unwrapper(16)
    assert [u(v) for v in (65530, 65535, 2, 7)] == [65530, 65535, 65538, 65543]

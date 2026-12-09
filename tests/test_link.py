"""Port detection, serial reconnects and the paced simulator link."""

from __future__ import annotations

import pytest

from hotfire import protocol as proto
from hotfire.link import PortInfo, SerialLink, SimLink, auto_port, rank_ports

CP210X = PortInfo("/dev/ttyUSB0", "CP2102 USB to UART", 0x10C4, 0xEA60, "0001")
CH340 = PortInfo("/dev/ttyUSB1", "USB-SERIAL CH340", 0x1A86, 0x7523, None)
BT = PortInfo("/dev/cu.Bluetooth-Incoming-Port", "n/a")
OTHER_USB = PortInfo("/dev/ttyACM0", "Some USB modem", 0x1234, 0x5678, "X")


def test_known_bridges_rank_first() -> None:
    assert rank_ports([BT, OTHER_USB, CP210X])[0] == CP210X
    assert rank_ports([BT, OTHER_USB])[0] == OTHER_USB
    assert CP210X.bridge == "Silicon Labs CP210x"
    assert "10C4:EA60" in CP210X.label() and "s/n 0001" in CP210X.label()


def test_auto_port_choices() -> None:
    assert auto_port([BT, CP210X]) == CP210X
    assert auto_port([BT]) == BT  # only one port: use it
    with pytest.raises(ValueError, match="--sim"):
        auto_port([])
    with pytest.raises(ValueError, match="several"):
        auto_port([CP210X, CH340])
    with pytest.raises(ValueError, match="no known ESP32"):
        auto_port([BT, OTHER_USB])


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, dt: float) -> None:
        self.t += max(dt, 1e-4)


class FakeSerial:
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks
        self.written: list[bytes] = []
        self.unplugged = False
        self.closed = False

    @property
    def in_waiting(self) -> int:
        if self.unplugged:
            raise OSError("device reports readiness to read but returned no data")
        return len(self.chunks[0]) if self.chunks else 0

    def read(self, n: int) -> bytes:
        return self.chunks.pop(0)

    def write(self, data: bytes) -> None:
        if self.unplugged:
            raise OSError("write failed")
        self.written.append(data)

    def close(self) -> None:
        self.closed = True


def test_serial_link_reconnects_and_follows_renamed_port() -> None:
    clock = FakeClock()
    boards = [FakeSerial([b"abc"]), FakeSerial([b"def"])]
    opened: list[str] = []
    available = {"/dev/ttyUSB0"}

    def opener(device: str, baud: int) -> FakeSerial:
        if device not in available:
            raise OSError(f"could not open port {device}")
        opened.append(device)
        return boards[len(opened) - 1]

    renamed = PortInfo("/dev/ttyUSB3", CP210X.description, CP210X.vid, CP210X.pid, "0001")
    link = SerialLink(
        CP210X, opener=opener, finder=lambda: [renamed], clock=clock, sleep=clock.sleep
    )
    assert link.read(0.1) == b"abc"
    assert link.write(b"\x01\x00")

    boards[0].unplugged = True  # cable yanked
    assert link.read(0.1) == b""
    assert not link.connected and boards[0].closed
    assert not link.write(b"x")

    # Board re-enumerates under a new name a moment later.
    available = {"/dev/ttyUSB3"}
    data = b""
    for _ in range(50):
        data += link.read(0.05)
        if data:
            break
    assert data == b"def"
    assert link.connected and link.reconnects == 1
    assert opened == ["/dev/ttyUSB0", "/dev/ttyUSB3"]


def test_serial_link_reports_busy_port() -> None:
    def opener(device: str, baud: int) -> FakeSerial:
        raise OSError("[Errno 16] Device or resource busy")

    with pytest.raises(OSError, match="serial monitor"):
        SerialLink(CP210X, opener=opener)


def test_sim_link_paces_real_time() -> None:
    clock = FakeClock()
    link = SimLink(speed=1.0, clock=clock, sleep=clock.sleep)
    dec = proto.StreamDecoder()
    frames = dec.feed(link.read(0.01))  # t = 0: just the boot HELLO
    assert [type(f) for f in frames] == [proto.Hello]
    clock.t = 1.0
    frames = dec.feed(link.read(0.01))
    samples = [f for f in frames if isinstance(f, proto.Sample)]
    assert 79 <= len(samples) <= 81  # one second at 80 SPS
    assert not link.done


def test_sim_link_speed_zero_is_instant() -> None:
    link = SimLink(speed=0)
    data = link.read(0.0)
    assert link.done and data.count(b"\x00") > 1000
    assert link.read(0.0) == b""
    assert link.duration > 10

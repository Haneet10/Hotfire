"""Byte links to a test stand: a real board over USB serial, or the simulator.

Both look the same to the rest of Hotfire: ``read(timeout)`` returns whatever
bytes arrived (possibly none), ``write(data)`` sends a frame to the device.

:class:`SerialLink` survives the things that happen on a real test range: the
USB cable gets yanked, the board resets, the port comes back under a
different name. It re-finds the board by its USB serial number and reopens
it with a capped backoff, counting each reconnect so the session log shows
it. :class:`SimLink` streams a :class:`~hotfire.simulate.SimulatedStand` at
wall-clock pace, so ``hotfire record --sim`` behaves like a real test.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from . import protocol as proto
from .simulate import SimulatedStand

BAUD = 921_600

#: USB-serial bridges found on ESP32 boards, by (VID, PID).
KNOWN_BRIDGES: dict[tuple[int, int], str] = {
    (0x10C4, 0xEA60): "Silicon Labs CP210x",
    (0x1A86, 0x7523): "WCH CH340",
    (0x1A86, 0x55D4): "WCH CH9102",
    (0x0403, 0x6001): "FTDI FT232R",
    (0x0403, 0x6015): "FTDI FT231X",
    (0x303A, 0x1001): "Espressif USB serial/JTAG",
}


class Link(Protocol):
    """Anything Hotfire can record from."""

    name: str

    def read(self, timeout: float) -> bytes: ...

    def write(self, data: bytes) -> bool: ...

    def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class PortInfo:
    """One serial port as the operating system reports it."""

    device: str
    description: str = ""
    vid: int | None = None
    pid: int | None = None
    serial_number: str | None = None

    @property
    def bridge(self) -> str | None:
        """The USB-serial chip, if it is one ESP32 boards use."""
        if self.vid is None or self.pid is None:
            return None
        return KNOWN_BRIDGES.get((self.vid, self.pid))

    def label(self) -> str:
        bits = [self.bridge or self.description or "unknown device"]
        if self.vid is not None and self.pid is not None:
            bits.append(f"{self.vid:04X}:{self.pid:04X}")
        if self.serial_number:
            bits.append(f"s/n {self.serial_number}")
        return ", ".join(bits)


def _serial_module() -> Any:
    try:
        import serial  # type: ignore[import-untyped]
        import serial.tools.list_ports  # type: ignore[import-untyped]
    except ImportError as exc:  # pragma: no cover - depends on the install
        raise RuntimeError(
            "talking to a real stand needs pyserial: pip install 'hotfire[serial]'"
        ) from exc
    return serial


def list_ports() -> list[PortInfo]:
    """Every serial port on this machine, likely ESP32 boards first."""
    serial = _serial_module()
    ports = [
        PortInfo(p.device, p.description or "", p.vid, p.pid, p.serial_number)
        for p in serial.tools.list_ports.comports()
    ]
    return rank_ports(ports)


def rank_ports(ports: list[PortInfo]) -> list[PortInfo]:
    """Sort known ESP32 bridges first, then any USB device, then the rest."""
    return sorted(ports, key=lambda p: (p.bridge is None, p.vid is None, p.device))


def auto_port(ports: list[PortInfo]) -> PortInfo:
    """Pick the stand's port, or explain why it can't be picked."""
    if not ports:
        raise ValueError("no serial ports found. Plug in the stand, or try --sim")
    boards = [p for p in ports if p.bridge]
    if len(boards) == 1:
        return boards[0]
    if len(boards) > 1:
        names = ", ".join(p.device for p in boards)
        raise ValueError(f"several ESP32-like boards connected ({names}); choose one with --port")
    if len(ports) == 1:
        return ports[0]
    names = ", ".join(p.device for p in ports)
    raise ValueError(f"no known ESP32 USB bridge among {names}; choose one with --port")


class SerialLink:
    """A USB-serial connection that reconnects by itself.

    ``opener`` and ``finder`` are injectable so the reconnect logic is
    testable without hardware; by default they are pyserial's.
    """

    def __init__(
        self,
        port: PortInfo,
        baud: int = BAUD,
        *,
        opener: Callable[[str, int], Any] | None = None,
        finder: Callable[[], list[PortInfo]] | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.port = port
        self.baud = baud
        self.name = f"{port.device} ({port.label()})"
        self.reconnects = 0
        self._opener = opener or self._pyserial_open
        self._finder = finder or list_ports
        self._clock = clock
        self._sleep = sleep
        self._dev: Any = None
        self._backoff = 0.25
        self._next_try = 0.0
        self._ever_open = False
        if not self._open():
            raise OSError(
                f"cannot open {port.device}. Is another program (a serial monitor, "
                "the Arduino IDE) holding it?"
            )

    @staticmethod
    def _pyserial_open(device: str, baud: int) -> Any:
        serial = _serial_module()
        return serial.Serial(device, baud, timeout=0)

    @property
    def connected(self) -> bool:
        return self._dev is not None

    def _open(self) -> bool:
        try:
            self._dev = self._opener(self.port.device, self.baud)
        except OSError:
            self._dev = None
            return False
        if self._ever_open:
            self.reconnects += 1
        self._ever_open = True
        self._backoff = 0.25
        return True

    def _drop(self) -> None:
        if self._dev is not None:
            with contextlib.suppress(OSError):
                self._dev.close()
        self._dev = None
        self._next_try = self._clock() + self._backoff

    def _try_reconnect(self) -> None:
        now = self._clock()
        if now < self._next_try:
            return
        # The board may come back under another name (COM5 -> COM6,
        # ttyUSB0 -> ttyUSB1); follow its USB serial number if it has one.
        if self.port.serial_number:
            try:
                for p in self._finder():
                    if p.serial_number == self.port.serial_number:
                        self.port = p
                        break
            except (OSError, RuntimeError):
                pass
        if not self._open():
            self._backoff = min(self._backoff * 2, 2.0)
            self._next_try = now + self._backoff

    def read(self, timeout: float) -> bytes:
        if self._dev is None:
            self._try_reconnect()
            if self._dev is None:
                self._sleep(min(timeout, 0.05))
                return b""
        deadline = self._clock() + timeout
        try:
            while True:
                waiting = self._dev.in_waiting
                if waiting:
                    return bytes(self._dev.read(waiting))
                if self._clock() >= deadline:
                    return b""
                self._sleep(0.002)
        except OSError:  # pyserial's SerialException subclasses OSError
            self._drop()
            return b""

    def write(self, data: bytes) -> bool:
        if self._dev is None:
            return False
        try:
            self._dev.write(data)
            return True
        except OSError:
            self._drop()
            return False

    def close(self) -> None:
        self._drop()


class SimLink:
    """The simulated stand, streamed at ``speed`` times real time.

    ``speed=0`` delivers the whole test at once (for scripts and tests).
    Commands written to it are recorded but ignored: the simulator follows
    its own scripted operator.
    """

    def __init__(
        self,
        stand: SimulatedStand | None = None,
        speed: float = 1.0,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.stand = stand or SimulatedStand()
        self.speed = speed
        self.name = f"simulated stand ({self.stand.motor.name})"
        self.reconnects = 0
        self.sent: list[bytes] = []
        self._frames = [(t, proto.encode(f)) for t, f in self.stand.frames()]
        self._i = 0
        self._clock = clock
        self._sleep = sleep
        self._t0: float | None = None

    @property
    def done(self) -> bool:
        return self._i >= len(self._frames)

    @property
    def duration(self) -> float:
        return self._frames[-1][0] if self._frames else 0.0

    def read(self, timeout: float) -> bytes:
        if self.done:
            self._sleep(min(timeout, 0.05))
            return b""
        if self.speed <= 0:
            self._i = len(self._frames)
            return b"".join(w for _, w in self._frames)
        if self._t0 is None:
            self._t0 = self._clock()
        sim_now = (self._clock() - self._t0) * self.speed
        start = self._i
        while self._i < len(self._frames) and self._frames[self._i][0] <= sim_now:
            self._i += 1
        if self._i == start:
            wait = (self._frames[self._i][0] - sim_now) / self.speed
            self._sleep(max(0.0, min(timeout, wait)))
            return b""
        return b"".join(w for _, w in self._frames[start : self._i])

    def write(self, data: bytes) -> bool:
        self.sent.append(data)
        return True

    def close(self) -> None:
        self._i = len(self._frames)

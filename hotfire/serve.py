"""``hotfire serve``: a WebSocket bridge between a test stand and browsers.

The bridge owns the serial port (or an interactive simulated stand) and
streams every byte the board sends to every connected browser, untouched, so
the dashboard decodes exactly what a USB connection would deliver. Browsers
send frames back; the bridge relays them to the board under four rules:

1. **One controller at a time.** Anyone can watch; only the client holding
   control may send COMMAND / CALIBRATE frames or touch the simulated bench.
2. **Heartbeat ownership.** The controller keeps control by sending commands
   (the dashboard sends HEARTBEAT every 200 ms, which the board needs anyway).
   The bridge never invents heartbeats: if the controller's tab freezes or
   its network drops, the board itself sees the heartbeat stop and disarms.
   Another client may take over once the controller has been silent for
   :data:`STALE_S`.
3. **Only host frames pass.** Each binary message must decode (COBS + CRC)
   to COMMAND or CALIBRATE frames; anything else is refused, not forwarded.
4. **Origins are checked.** A web page from any site can open a WebSocket to
   ``localhost``, so the bridge only accepts the Hotfire dashboard and local
   pages unless told otherwise (``--allow-origin``), and listens on loopback
   by default.

Text messages are JSON: clients send ``{"op": "take"}``, ``{"op": "release"}``
or ``{"op": "bench", ...}``; the bridge sends ``welcome``, ``status`` and
``refused`` messages. See ``docs/protocol.md`` for the full message list.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from . import __version__
from . import protocol as proto
from .bench import Bench, BenchError, LiveSimLink
from .link import Link

DEFAULT_PORT = 8765
STALE_S = 1.0  #: controller silence after which another client may take over
STATUS_PERIOD_S = 1.0
DASHBOARD_ORIGIN = "https://haneet10.github.io"
DASHBOARD_URL = f"{DASHBOARD_ORIGIN}/Hotfire/"
BRIDGE_PROTOCOL = 1


def origin_allowed(origin: str | None, extra: Iterable[str] = ()) -> bool:
    """The dashboard, pages served from this machine, and anything in ``extra``.

    Tools without an Origin header (scripts, ``websocat``) are allowed: they
    are already running on the machine. Browsers always send one.
    """
    if origin is None:
        return True
    origin = origin.rstrip("/").lower()
    if origin in {o.rstrip("/").lower() for o in extra} or origin == DASHBOARD_ORIGIN:
        return True
    for local in ("http://localhost", "http://127.0.0.1", "http://[::1]"):
        if origin == local or origin.startswith(local + ":"):
            return True
    return False


def host_frames(data: bytes) -> list[proto.Command | proto.Calibrate] | str:
    """Validate a browser's binary message; return its frames or why it was refused."""
    if not data.endswith(b"\x00"):
        return "frames must end with the 0x00 delimiter"
    dec = proto.StreamDecoder()
    frames = dec.feed(data)
    if dec.errors:
        return "corrupt frame (COBS or CRC)"
    if not frames:
        return "no frame in message"
    out: list[proto.Command | proto.Calibrate] = []
    for f in frames:
        if not isinstance(f, proto.Command | proto.Calibrate):
            return f"{type(f).__name__.upper()} frames go from the board to the host, not back"
        out.append(f)
    return out


@dataclass(slots=True, eq=False)
class Client:
    id: int
    ws: ServerConnection
    origin: str | None
    queue: asyncio.Queue[bytes | str] = field(default_factory=lambda: asyncio.Queue(256))
    dropped: int = 0

    def send(self, msg: bytes | str) -> None:
        """Queue without blocking the board pump; a client too slow to keep up loses frames."""
        try:
            self.queue.put_nowait(msg)
        except asyncio.QueueFull:
            self.dropped += 1


class Bridge:
    """Relays one link to any number of WebSocket clients. Run with :meth:`serve`."""

    def __init__(
        self,
        link: Link,
        *,
        kind: str,
        allow_origins: Iterable[str] = (),
        clock: Callable[[], float] = time.monotonic,
        on_log: Callable[[str], None] | None = None,
    ) -> None:
        self.link = link
        self.kind = kind
        self.allow = tuple(allow_origins)
        self.clients: dict[int, Client] = {}
        self.controller: int | None = None
        self.last_command = 0.0
        self.bytes_in = 0
        self.frames_to_board = 0
        self._ids = itertools.count(1)
        self._clock = clock
        self._log = on_log or (lambda _: None)
        self._dec = proto.StreamDecoder()
        self._last_hello: bytes | None = None
        # The board pump reads in a worker thread; writes go through the same lock
        # so a simulated stand is never advanced from two threads at once.
        self._io = threading.Lock()
        self._stop = asyncio.Event()

    # -------------------------------------------------------------- status

    @property
    def bench(self) -> Bench | None:
        return self.link.bench if isinstance(self.link, LiveSimLink) else None

    def status(self, you: int | None = None) -> dict[str, Any]:
        msg: dict[str, Any] = {
            "type": "status",
            "clients": len(self.clients),
            "controller": self.controller,
            "controller_fresh": self.controller is not None and not self._stale(),
            "bytes_from_board": self.bytes_in,
        }
        if you is not None:
            msg["you"] = you
        if self.bench is not None:
            msg["bench"] = self.bench.snapshot().to_dict()
        return msg

    def _stale(self) -> bool:
        return self._clock() - self.last_command > STALE_S

    def _broadcast_status(self) -> None:
        for c in self.clients.values():
            c.send(json.dumps(self.status(c.id)))

    # ------------------------------------------------------------ board io

    def _on_board_bytes(self, data: bytes) -> None:
        self.bytes_in += len(data)
        for f in self._dec.feed(data):
            if isinstance(f, proto.Hello):
                self._last_hello = proto.encode(f)
        for c in self.clients.values():
            c.send(data)

    def _read(self) -> bytes:
        with self._io:
            return self.link.read(0.02)

    def _write(self, data: bytes) -> bool:
        with self._io:
            return self.link.write(data)

    def _bench_apply(self, msg: dict[str, Any]) -> None:
        assert self.bench is not None
        with self._io:
            apply_bench(self.bench, msg)

    async def pump(self) -> None:
        """Read the board forever, fan its bytes out; status once a second."""
        next_status = self._clock()
        while not self._stop.is_set():
            data = await asyncio.to_thread(self._read)
            if data:
                self._on_board_bytes(data)
            if self._clock() >= next_status:
                self._broadcast_status()
                next_status = self._clock() + STATUS_PERIOD_S

    # ------------------------------------------------------------- clients

    def _refuse(self, c: Client, why: str, **extra: Any) -> None:
        c.send(json.dumps({"type": "refused", "why": why, **extra}))

    async def handle_text(self, c: Client, text: str) -> None:
        try:
            msg = json.loads(text)
            op = msg["op"]
        except (ValueError, KeyError, TypeError):
            return self._refuse(c, 'expected JSON like {"op": "take"}')
        if op == "take":
            if self.controller in (None, c.id) or self._stale():
                if self.controller not in (None, c.id):
                    self._log(f"client {c.id} took control from silent client {self.controller}")
                self.controller = c.id
                self.last_command = self._clock()
            else:
                return self._refuse(c, "another client is in control", op=op)
        elif op == "release":
            if self.controller == c.id:
                self.controller = None
        elif op == "bench":
            if self.controller != c.id:
                return self._refuse(c, "take control before touching the bench", op=op)
            if self.bench is None:
                return self._refuse(c, "this is a real stand: use your hands", op=op)
            try:
                await asyncio.to_thread(self._bench_apply, msg)
            except (BenchError, ValueError, TypeError) as exc:
                return self._refuse(c, str(exc), op=op)
        else:
            return self._refuse(c, f"unknown op {op!r}")
        self._broadcast_status()

    async def handle_binary(self, c: Client, data: bytes) -> None:
        if self.controller != c.id:
            return self._refuse(c, "watching only: take control to send commands")
        frames = host_frames(data)
        if isinstance(frames, str):
            return self._refuse(c, frames)
        if not await asyncio.to_thread(self._write, data):
            return self._refuse(c, "the board is not connected")
        self.frames_to_board += len(frames)
        self.last_command = self._clock()

    async def _writer(self, c: Client) -> None:
        while True:
            msg = await c.queue.get()
            await c.ws.send(msg)

    async def handler(self, ws: ServerConnection) -> None:
        origin = ws.request.headers.get("Origin") if ws.request else None
        c = Client(next(self._ids), ws, origin)
        self.clients[c.id] = c
        self._log(f"client {c.id} connected ({origin or 'no origin'})")
        welcome = {
            "type": "welcome",
            "bridge": BRIDGE_PROTOCOL,
            "version": __version__,
            "you": c.id,
            "kind": self.kind,
            "link": self.link.name,
            "stale_s": STALE_S,
        }
        c.send(json.dumps(welcome))
        if self._last_hello:
            c.send(self._last_hello)  # calibration now, not in up to a second
        self._broadcast_status()
        writer = asyncio.create_task(self._writer(c))
        try:
            async for msg in ws:
                if isinstance(msg, str):
                    await self.handle_text(c, msg)
                else:
                    await self.handle_binary(c, msg)
        except ConnectionClosed:
            pass
        finally:
            writer.cancel()
            del self.clients[c.id]
            if self.controller == c.id:
                self.controller = None  # the board's own heartbeat timeout disarms it
            self._log(f"client {c.id} left")
            self._broadcast_status()

    def check_origin(self, conn: ServerConnection, request: Request) -> Response | None:
        origin = request.headers.get("Origin")
        if origin_allowed(origin, self.allow):
            return None
        self._log(f"refused a connection from {origin}")
        return Response(
            403,
            "Forbidden",
            Headers([("Content-Type", "text/plain")]),
            f"origin {origin} is not allowed; restart with --allow-origin {origin}\n".encode(),
        )

    async def start(self, host: str, port: int) -> Server:
        server = await serve(
            self.handler,
            host,
            port,
            process_request=self.check_origin,
            max_size=4096,  # host frames are tiny; refuse floods
            ping_interval=5,
            ping_timeout=5,
        )
        return server

    def stop(self) -> None:
        self._stop.set()


def apply_bench(bench: Bench, msg: dict[str, Any]) -> None:
    """Apply a ``{"op": "bench", ...}`` message to the simulated stand."""
    known = {"op", "key", "igniter", "load_n", "thermocouple", "reload"}
    unknown = set(msg) - known
    if unknown:
        raise ValueError(f"unknown bench field(s): {', '.join(sorted(unknown))}")
    if "key" in msg:
        bench.set_key(_bool(msg["key"], "key"))
    if "igniter" in msg:
        bench.set_igniter(_bool(msg["igniter"], "igniter"))
    if "load_n" in msg:
        bench.set_load(float(msg["load_n"]))
    if "thermocouple" in msg:
        bench.set_thermocouple(_bool(msg["thermocouple"], "thermocouple"))
    if msg.get("reload"):
        bench.reload()


def _bool(v: object, name: str) -> bool:
    if not isinstance(v, bool):
        raise ValueError(f"{name} must be true or false")
    return v


async def run_bridge(
    bridge: Bridge,
    host: str = "127.0.0.1",
    port: int = DEFAULT_PORT,
    ready: Callable[[Server], None] | None = None,
) -> None:
    """Serve until cancelled (Ctrl+C)."""
    server = await bridge.start(host, port)
    if ready:
        ready(server)
    pump = asyncio.create_task(bridge.pump())
    try:
        await asyncio.gather(server.serve_forever(), pump)
    finally:
        bridge.stop()
        pump.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await pump
        server.close()
        bridge.link.close()

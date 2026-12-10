"""The WebSocket bridge: fan-out, one controller, heartbeat ownership, origin checks."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import InvalidStatus

from hotfire import protocol as proto
from hotfire.bench import LiveSimLink
from hotfire.interlock import Cmd, State
from hotfire.serve import Bridge, host_frames, origin_allowed


def cmd(c: Cmd, seq: int = 1) -> bytes:
    return proto.encode(proto.Command(seq, 0, int(c)))


@contextlib.asynccontextmanager
async def running_bridge(speed: float = 4.0) -> AsyncIterator[tuple[Bridge, str]]:
    bridge = Bridge(LiveSimLink(speed=speed), kind="simulator")
    server = await bridge.start("127.0.0.1", 0)
    port = next(iter(server.sockets)).getsockname()[1]
    pump = asyncio.create_task(bridge.pump())
    try:
        yield bridge, f"ws://127.0.0.1:{port}"
    finally:
        bridge.stop()
        pump.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await pump
        server.close()
        await server.wait_closed()


class Peer:
    """A test client that sorts what it receives into JSON and board frames."""

    def __init__(self, ws: ClientConnection) -> None:
        self.ws = ws
        self.json: list[dict[str, Any]] = []
        self.frames: list[proto.Frame] = []
        self._dec = proto.StreamDecoder()

    async def pump(self, seconds: float) -> None:
        loop = asyncio.get_running_loop()
        end = loop.time() + seconds
        while (left := end - loop.time()) > 0:
            try:
                msg = await asyncio.wait_for(self.ws.recv(), left)
            except TimeoutError:
                return
            if isinstance(msg, str):
                self.json.append(json.loads(msg))
            else:
                self.frames += self._dec.feed(msg)

    async def until(self, pred: Callable[[], bool], seconds: float = 5.0) -> None:
        loop = asyncio.get_running_loop()
        end = loop.time() + seconds
        while not pred() and loop.time() < end:
            await self.pump(0.05)
        assert pred(), "condition not reached"

    def last(self, kind: str) -> dict[str, Any]:
        return [m for m in self.json if m["type"] == kind][-1]

    def kinds(self) -> list[str]:
        return [m["type"] for m in self.json]

    def events(self) -> list[tuple[int, int, int]]:
        return [
            (f.from_state, f.to_state, f.reason) for f in self.frames if isinstance(f, proto.Event)
        ]


def run(coro: Callable[[], Awaitable[None]]) -> None:
    asyncio.run(asyncio.wait_for(coro(), 30))


def test_origin_rules() -> None:
    assert origin_allowed(None)
    assert origin_allowed("https://haneet10.github.io")
    assert origin_allowed("http://localhost:5173") and origin_allowed("http://127.0.0.1")
    assert not origin_allowed("https://evil.example")
    assert not origin_allowed("http://localhost.evil.example")
    assert origin_allowed("https://lab.example/", ["https://lab.example"])


def test_only_host_frames_are_relayed() -> None:
    ok = host_frames(cmd(Cmd.ARM) + proto.encode(proto.Calibrate(2, 0, 4000.0, 0)))
    assert isinstance(ok, list) and len(ok) == 2
    assert "board to the host" in str(host_frames(proto.encode(proto.Event(1, 0, 0, 1, 1))))
    assert "CRC" in str(host_frames(b"\x05\x10\x01\x02\x03\x00"))
    assert "delimiter" in str(host_frames(cmd(Cmd.ARM)[:-1]))


def test_watchers_get_the_raw_stream_and_the_calibration_at_once() -> None:
    async def body() -> None:
        async with running_bridge() as (_, url), connect(url) as ws:
            peer = Peer(ws)
            await peer.until(lambda: any(isinstance(f, proto.Sample) for f in peer.frames))
            assert peer.json[0]["type"] == "welcome"
            assert peer.json[0]["kind"] == "simulator"
            assert isinstance(peer.frames[0], proto.Hello)
            await peer.until(lambda: "status" in peer.kinds())
            assert peer.last("status")["bench"]["state"] == "SAFE"

    run(body)


def test_controller_fires_through_the_bridge_and_watchers_cannot_command() -> None:
    async def body() -> None:
        async with running_bridge() as (bridge, url), connect(url) as a, connect(url) as b:
            pa, pb = Peer(a), Peer(b)
            await b.send(cmd(Cmd.ARM))
            await pb.until(lambda: "refused" in pb.kinds())
            assert "watching only" in pb.last("refused")["why"]

            await a.send(json.dumps({"op": "take"}))
            await a.send(json.dumps({"op": "bench", "key": True}))
            await pa.until(lambda: pa.json and pa.last("status").get("bench", {}).get("key"))
            await b.send(json.dumps({"op": "take"}))
            await pb.until(lambda: pb.kinds().count("refused") == 2)
            assert "another client" in pb.last("refused")["why"]

            async def operate() -> None:
                seq = 1
                for c in [Cmd.HEARTBEAT, Cmd.ARM, Cmd.HEARTBEAT, Cmd.FIRE]:
                    seq += 1
                    await a.send(cmd(c, seq))
                    await asyncio.sleep(0.05)
                for _ in range(30):  # heartbeat through the countdown (sim runs 4x)
                    seq += 1
                    await a.send(cmd(Cmd.HEARTBEAT, seq))
                    await asyncio.sleep(0.05)

            op = asyncio.create_task(operate())
            await pb.until(
                lambda: (State.COUNTDOWN, State.FIRING) in [(s, d) for s, d, _ in pb.events()],
                seconds=8,
            )
            await op
            assert bridge.frames_to_board >= 30

    run(body)


def test_controller_leaving_frees_control_and_the_board_disarms_itself() -> None:
    async def body() -> None:
        async with running_bridge() as (bridge, url):
            async with connect(url) as a:
                await a.send(json.dumps({"op": "take"}))
                await a.send(json.dumps({"op": "bench", "key": True}))
                await a.send(cmd(Cmd.ARM))
                pa = Peer(a)
                await pa.until(lambda: (0, 1, 1) in pa.events())
                assert bridge.controller is not None
            async with connect(url) as b:
                pb = Peer(b)
                # No one sends heartbeats now, and the bridge never fakes them.
                await pb.until(lambda: (1, 0, 6) in pb.events(), seconds=5)
                assert bridge.controller is None
                await b.send(json.dumps({"op": "take"}))
                await pb.until(lambda: pb.json and pb.last("status")["controller"] == 2)

    run(body)


def test_silent_controller_can_be_taken_over() -> None:
    async def body() -> None:
        async with running_bridge() as (bridge, url), connect(url) as a, connect(url) as b:
            await a.send(json.dumps({"op": "take"}))
            pb = Peer(b)
            await pb.until(lambda: bridge.controller == 1)
            await asyncio.sleep(1.2)  # a goes quiet past STALE_S
            await b.send(json.dumps({"op": "take"}))
            await pb.until(lambda: bridge.controller == 2)

    run(body)


def test_bench_errors_come_back_as_refusals() -> None:
    async def body() -> None:
        async with running_bridge() as (_, url), connect(url) as a:
            pa = Peer(a)
            await a.send(json.dumps({"op": "bench", "key": True}))
            await a.send(json.dumps({"op": "take"}))
            await a.send(json.dumps({"op": "bench", "key": True}))
            await a.send(json.dumps({"op": "bench", "reload": True}))
            await a.send(json.dumps({"op": "bench", "warp": 9}))
            await a.send("not json")
            await pa.until(lambda: pa.kinds().count("refused") == 4)
            whys = [m["why"] for m in pa.json if m["type"] == "refused"]
            assert "take control" in whys[0]
            assert "key off" in whys[1]
            assert "warp" in whys[2]
            assert "JSON" in whys[3]

    run(body)


def test_foreign_origins_are_rejected() -> None:
    async def body() -> None:
        async with running_bridge() as (_, url):
            with pytest.raises(InvalidStatus) as err:
                async with connect(url, origin="https://evil.example"):  # type: ignore[arg-type]
                    pass
            assert err.value.response.status_code == 403
            async with connect(url, origin="https://haneet10.github.io") as ws:  # type: ignore[arg-type]
                assert json.loads(await ws.recv())["type"] == "welcome"

    run(body)

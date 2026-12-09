"""Golden vectors shared by the Python reference and the C++ firmware core.

``python -m hotfire.golden`` rewrites ``tests/golden/``; the Python test suite
fails if the checked-in files are stale, and the firmware's native tests
replay the same files, so the two implementations cannot drift apart.

File formats (plain text, one record per line, ``#`` comments):

``frames.txt``
    ``<name> <payload-hex> <wire-hex>``

``interlock.txt``
    ``scenario <name>`` resets a fresh interlock with the default config,
    then each step is ``<now_ms> <key> <continuity> <fault> <cmd> <state>
    <relay> <n> [<src> <dst> <reason>]*`` with all values as integers.
"""

from __future__ import annotations

import random
from collections.abc import Iterator
from pathlib import Path

from . import protocol as proto
from .interlock import Cmd, Inputs, Interlock

GOLDEN_DIR = Path(__file__).resolve().parent.parent / "tests" / "golden"

F = proto.Flags


def golden_frames() -> list[tuple[str, proto.Frame]]:
    """Representative frames, including edge values and zero-heavy payloads."""
    return [
        ("hello", proto.Hello(1, 0, 1, 80, 4302.0, 84210)),
        ("sample_idle", proto.Sample(2, 12500, 84213, 72, 0, F.HEARTBEAT)),
        (
            "sample_firing",
            proto.Sample(517, 6012500, 671_002, 77, 3, F.KEY | F.RELAY | F.HEARTBEAT),
        ),
        ("sample_negative", proto.Sample(3, 25000, -1234567, -40, 0, F.TC_FAULT)),
        ("sample_extremes", proto.Sample(0xFFFF, 0xFFFFFFFF, (1 << 23) - 1, 32767, 4, F(0x3F))),
        ("sample_zeros", proto.Sample(0, 0, 0, 0, 0, F(0))),
        ("event_armed", proto.Event(240, 2_000_000, 0, 1, 1)),
        ("event_refused", proto.Event(241, 2_100_000, 0, 0, 15)),
        ("command_arm", proto.Command(9, 2_000_000, int(Cmd.ARM))),
        ("command_heartbeat", proto.Command(10, 2_200_000, int(Cmd.HEARTBEAT))),
        ("calibrate", proto.Calibrate(11, 2_400_000, 4287.5, 83_950)),
        ("calibrate_negative", proto.Calibrate(12, 0, -1021.25, -2_000_000)),
    ]


def _scripted() -> Iterator[tuple[str, list[Inputs]]]:
    def hb(t: int) -> Inputs:
        return Inputs(t, True, True, False, Cmd.HEARTBEAT)

    yield (
        "happy_path",
        [
            Inputs(0, False, True),
            Inputs(100, True, True),
            hb(200),
            Inputs(300, True, True, False, Cmd.ARM),
            hb(600),
            Inputs(700, True, True, False, Cmd.FIRE),
            hb(1000),
            hb(1400),
            hb(1800),
            hb(2200),
            hb(2600),
            hb(3000),
            hb(3400),
            hb(3699),
            hb(3700),
            Inputs(3800, True, False),
            Inputs(4500, True, False),
            Inputs(5199, True, False),
            Inputs(5200, True, False),
            Inputs(5300, True, False),
            Inputs(5400, False, False),
        ],
    )
    yield (
        "refusals",
        [
            Inputs(0, False, True, False, Cmd.ARM),
            Inputs(10, True, False, False, Cmd.ARM),
            Inputs(20, True, True, False, Cmd.FIRE),
            Inputs(30, True, True, False, Cmd.ARM),
            Inputs(40, True, True, False, Cmd.DISARM),
            Inputs(50, True, True, False, Cmd.ARM),
            Inputs(60, False, True),
            Inputs(70, True, True, False, Cmd.ARM),
        ],
    )
    yield (
        "aborts",
        [
            Inputs(0, True, True, False, Cmd.ARM),
            Inputs(100, True, True, False, Cmd.FIRE),
            Inputs(200, True, True, False, Cmd.ABORT),
            Inputs(300, False, True),
            Inputs(400, True, True, False, Cmd.ARM),
            Inputs(500, True, True),
            Inputs(901, True, True),
            Inputs(1000, False, True),
            Inputs(1100, True, True, False, Cmd.ARM),
            Inputs(1200, True, False, False, Cmd.HEARTBEAT),
        ],
    )
    yield (
        "lockout",
        [
            Inputs(0, True, True, False, Cmd.ARM),
            Inputs(100, True, True, True, Cmd.HEARTBEAT),
            Inputs(200, True, True, False, Cmd.ARM),
            Inputs(300, False, True, True),
            Inputs(400, False, True, False),
            Inputs(500, True, True, False, Cmd.ARM),
        ],
    )
    yield (
        "arm_timeout",
        [Inputs(0, True, True, False, Cmd.ARM)] + [hb(t) for t in range(400, 60_400, 400)],
    )


def _fuzz(seed: int, steps: int) -> list[Inputs]:
    rng = random.Random(seed)
    t = 0
    key = cont = False
    fault = False
    out = []
    cmds = list(Cmd)
    for _ in range(steps):
        t += rng.choice((1, 5, 50, 200, 400, 700, 1500))
        if rng.random() < 0.08:
            key = not key
        if rng.random() < 0.06:
            cont = not cont
        fault = rng.random() < 0.02
        cmd = rng.choice(cmds) if rng.random() < 0.6 else Cmd.NONE
        out.append(Inputs(t, key, cont, fault, cmd))
    return out


def golden_scenarios() -> list[tuple[str, list[Inputs]]]:
    """Scripted scenarios plus seeded random walks through every state."""
    scen = list(_scripted())
    scen += [(f"fuzz_{s}", _fuzz(s, 400)) for s in range(6)]
    return scen


def render_frames() -> str:
    lines = ["# name payload-hex wire-hex  (generated by python -m hotfire.golden)"]
    for name, frame in golden_frames():
        lines.append(f"{name} {proto.payload_bytes(frame).hex()} {proto.encode(frame).hex()}")
    return "\n".join(lines) + "\n"


def render_interlock() -> str:
    lines = [
        "# now key cont fault cmd | state relay n [src dst reason]*  "
        "(generated by python -m hotfire.golden)"
    ]
    for name, steps in golden_scenarios():
        lines.append(f"scenario {name}")
        lock = Interlock()
        for inp in steps:
            trs = lock.step(inp)
            flat = " ".join(f"{int(tr.src)} {int(tr.dst)} {int(tr.reason)}" for tr in trs)
            lines.append(
                f"{inp.now_ms} {int(inp.key)} {int(inp.continuity)} {int(inp.fault)} {int(inp.cmd)} "
                f"{int(lock.state)} {int(lock.relay)} {len(trs)}" + (f" {flat}" if flat else "")
            )
    return "\n".join(lines) + "\n"


def write(directory: Path = GOLDEN_DIR) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "frames.txt").write_text(render_frames())
    (directory / "interlock.txt").write_text(render_interlock())


if __name__ == "__main__":  # pragma: no cover
    write()
    print(f"wrote golden vectors to {GOLDEN_DIR}")

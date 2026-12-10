"""The interactive stand obeys the host like the firmware does."""

from __future__ import annotations

import pytest

from hotfire import protocol as proto
from hotfire.analysis import analyze
from hotfire.bench import Bench, BenchError, LiveSimLink, calibration_valid
from hotfire.calibration import G0, run_wizard
from hotfire.capture import from_wire
from hotfire.interlock import Cmd, Reason, State
from hotfire.simulate import SimulatedStand


class Host:
    """A scripted operator console talking to a bench over bytes."""

    def __init__(self, bench: Bench) -> None:
        self.bench = bench
        self.wire = bytearray()
        self.dec = proto.StreamDecoder()
        self.frames: list[proto.Frame] = []
        self.heartbeat = True
        self._seq = 0

    def send(self, cmd: Cmd) -> None:
        self._seq += 1
        self.bench.receive(proto.encode(proto.Command(self._seq, 0, int(cmd))))

    def calibrate(self, cpn: float, zero: int) -> None:
        self._seq += 1
        self.bench.receive(proto.encode(proto.Calibrate(self._seq, 0, cpn, zero)))

    def run(self, seconds: float) -> None:
        end = self.bench.now_ms + round(seconds * 1000)
        while self.bench.now_ms < end:
            step_to = min(end, self.bench.now_ms + 200)
            if self.heartbeat:
                self.send(Cmd.HEARTBEAT)
            out = self.bench.advance(step_to)
            self.wire += out
            self.frames += self.dec.feed(out)

    def events(self) -> list[tuple[State, State, Reason]]:
        return [
            (State(f.from_state), State(f.to_state), Reason(f.reason))
            for f in self.frames
            if isinstance(f, proto.Event)
        ]

    def hellos(self) -> list[proto.Hello]:
        return [f for f in self.frames if isinstance(f, proto.Hello)]


def fire(host: Host) -> None:
    host.bench.set_key(True)
    host.run(0.5)
    host.send(Cmd.ARM)
    host.run(0.5)
    host.send(Cmd.FIRE)
    host.run(9.0)


def test_operator_fires_the_motor_and_the_capture_matches_the_scripted_sim() -> None:
    host = Host(Bench())
    host.run(1.0)
    fire(host)
    assert [(a, b) for a, b, _ in host.events()] == [
        (State.SAFE, State.ARMED),
        (State.ARMED, State.COUNTDOWN),
        (State.COUNTDOWN, State.FIRING),
        (State.FIRING, State.SAFE),
    ]
    assert not host.bench.motor_loaded and not host.bench.igniter
    rep = analyze(from_wire(bytes(host.wire)))
    _, truth = SimulatedStand().run()
    assert rep.designation == "H127"
    assert rep.total_impulse == pytest.approx(truth.burn.total_impulse, rel=0.01)
    assert rep.peak_temp is not None and rep.peak_temp > 40


def test_heartbeat_loss_disarms() -> None:
    host = Host(Bench())
    host.bench.set_key(True)
    host.run(0.4)
    host.send(Cmd.ARM)
    host.run(0.4)
    host.heartbeat = False
    host.run(1.0)
    assert host.events()[-1] == (State.ARMED, State.SAFE, Reason.HEARTBEAT_LOST)


def test_software_alone_cannot_fire_without_the_key() -> None:
    host = Host(Bench())
    host.run(0.3)
    host.send(Cmd.ARM)
    host.run(0.3)
    host.send(Cmd.FIRE)
    host.run(5.0)
    assert host.events() == [
        (State.SAFE, State.SAFE, Reason.REFUSED_KEY),
        (State.SAFE, State.SAFE, Reason.REFUSED_STATE),
    ]
    rec = from_wire(bytes(host.wire))
    assert rec.thrust.max() < 1.0
    assert not any(s.flags & proto.Flags.RELAY for s in host.frames if isinstance(s, proto.Sample))


def test_second_fire_needs_a_reload_igniter_and_key_cycle() -> None:
    host = Host(Bench())
    fire(host)
    with pytest.raises(BenchError, match="key off"):
        host.bench.reload()
    host.send(Cmd.ARM)  # key still on from the first fire: refused, igniter is open anyway
    host.run(0.2)
    assert host.events()[-1][2] == Reason.REFUSED_KEY_CYCLE
    host.bench.set_key(False)
    host.run(0.2)
    host.bench.reload()
    host.bench.set_igniter(True)
    assert host.bench.motor_loaded
    n_before = len(host.events())
    fire(host)
    assert [b for _, b, _ in host.events()[n_before:]][-1] == State.SAFE
    assert host.events()[-2][1] == State.FIRING


def test_firing_without_a_motor_only_burns_the_igniter() -> None:
    host = Host(Bench())
    fire(host)
    host.bench.set_key(False)
    host.run(0.2)
    host.bench.set_igniter(True)  # fresh igniter, but no reload
    start = len(host.wire)
    fire(host)
    rec = from_wire(bytes(host.wire[start:]))
    assert rec.thrust.max() < 1.0


def test_tare_zeroes_a_static_load_and_acknowledges() -> None:
    bench = Bench()
    host = Host(bench)
    bench.set_load(19.6)  # 2 kg hanging
    host.run(0.5)
    host.send(Cmd.TARE)
    host.run(1.0)
    expected = bench.sensors.zero_offset + 19.6 * bench.sensors.counts_per_newton
    assert bench.zero_offset == pytest.approx(expected, abs=40)  # 40-sample mean of 40-count noise
    assert host.hellos()[-1].zero_offset == bench.zero_offset


def test_tare_is_refused_while_armed() -> None:
    host = Host(Bench())
    host.bench.set_key(True)
    host.run(0.2)
    host.send(Cmd.ARM)
    host.run(0.2)
    host.send(Cmd.TARE)
    host.run(0.2)
    assert host.events()[-1] == (State.ARMED, State.ARMED, Reason.REFUSED_STATE)


def test_calibrate_frames_are_validated_like_the_firmware() -> None:
    host = Host(Bench())
    host.calibrate(4000.5, 1234)
    host.run(0.1)
    assert (host.hellos()[-1].counts_per_newton, host.hellos()[-1].zero_offset) == (4000.5, 1234)
    host.calibrate(0.5, 0)
    host.run(0.1)
    assert host.events()[-1][2] == Reason.REFUSED_VALUE
    assert calibration_valid(-2000.0, 0) and not calibration_valid(float("nan"), 0)
    assert not calibration_valid(100.0, 1 << 23)


def test_unplugged_thermocouple_locks_out_until_key_off() -> None:
    host = Host(Bench())
    host.bench.set_key(True)
    host.run(0.2)
    host.bench.set_thermocouple(False)
    host.run(0.5)
    assert host.events()[-1] == (State.SAFE, State.LOCKOUT, Reason.SENSOR_FAULT)
    host.bench.set_thermocouple(True)
    host.run(0.2)
    assert host.bench.state == State.LOCKOUT  # key still on
    host.bench.set_key(False)
    host.run(0.2)
    assert host.events()[-1] == (State.LOCKOUT, State.SAFE, Reason.FAULT_CLEARED)


def test_bench_refuses_unsafe_hands() -> None:
    bench = Bench(key=True)
    host = Host(bench)
    host.run(0.2)
    host.send(Cmd.ARM)
    host.run(0.2)
    with pytest.raises(BenchError):
        bench.set_igniter(True)
    with pytest.raises(BenchError):
        bench.set_load(float("inf"))


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, dt: float) -> None:
        self.t += max(dt, 1e-3)


def test_calibration_wizard_recovers_the_simulated_cell() -> None:
    clock = FakeClock()
    link = LiveSimLink(clock=clock, sleep=clock.sleep)
    mass = 2.0
    answers = iter(["", "", "y"])

    def ask(prompt: str) -> str:
        answer = next(answers)
        if "Store" not in prompt and link.bench.load_n == 0.0 and clock.t > 0:
            link.bench.set_load(mass * G0)  # the operator hangs the mass
        return answer

    cal = run_wizard(link, mass, seconds=3.0, ask=ask, say=lambda _: None, clock=clock)
    assert cal is not None
    true = link.bench.sensors
    assert cal.counts_per_newton == pytest.approx(true.counts_per_newton, rel=2e-3)
    assert cal.zero_offset == pytest.approx(true.zero_offset, abs=20)
    assert link.bench.counts_per_newton == pytest.approx(cal.counts_per_newton, rel=1e-6)


def test_live_link_paces_by_the_clock_and_buffers_written_commands() -> None:
    clock = FakeClock()
    link = LiveSimLink(clock=clock, sleep=clock.sleep, speed=2.0)
    first = link.read(0.05)
    assert proto.decode(first.split(b"\x00")[0]) is not None  # boot HELLO
    clock.t = 1.0
    link.write(proto.encode(proto.Command(1, 0, int(Cmd.HEARTBEAT))))
    frames = proto.StreamDecoder().feed(link.read(0.05))
    samples = [f for f in frames if isinstance(f, proto.Sample)]
    assert 150 <= len(samples) <= 165  # 2 s of sim time at 80 SPS
    assert link.bench.now_ms == 2000
    with pytest.raises(ValueError):
        LiveSimLink(speed=0)

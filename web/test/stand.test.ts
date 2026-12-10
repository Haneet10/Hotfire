import { describe, expect, it } from 'vitest';
import { Cmd, Reason, State } from '../src/interlock';
import { encode, Flag } from '../src/protocol';
import { Bench, MOTOR } from '../src/stand';
import { Telemetry } from '../src/telemetry';

/** Drive a bench like the dashboard does: heartbeat every 200 ms, bytes into telemetry. */
class Console {
  readonly tel = new Telemetry();
  heartbeat = true;
  private seq = 0;
  constructor(readonly bench: Bench) {
    this.tel.propellantMassKg = MOTOR.propellant_mass_kg;
  }
  send(c: Cmd): void {
    this.bench.receive(encode({ type: 'command', seq: ++this.seq, tUs: 0, command: c }));
  }
  run(s: number): void {
    const end = this.bench.nowMs + Math.round(s * 1000);
    while (this.bench.nowMs < end) {
      if (this.heartbeat) this.send(Cmd.HEARTBEAT);
      this.tel.feed(this.bench.advance(Math.min(end, this.bench.nowMs + 200)));
    }
  }
  fire(): void {
    this.bench.setKey(true);
    this.run(0.5);
    this.send(Cmd.ARM);
    this.run(0.5);
    this.send(Cmd.FIRE);
    this.run(9);
  }
}

describe('in-browser stand', () => {
  it('fires the motor through the interlock and the console reduces the burn', () => {
    const c = new Console(new Bench(11));
    c.run(1);
    c.fire();
    expect(c.tel.events.map((e) => [e.from, e.to])).toEqual([
      [State.SAFE, State.ARMED],
      [State.ARMED, State.COUNTDOWN],
      [State.COUNTDOWN, State.FIRING],
      [State.FIRING, State.SAFE],
    ]);
    const r = c.tel.report!;
    expect(r).not.toBeNull();
    expect(r.designation).toMatch(/^H12\d$/);
    expect(r.totalImpulse).toBeCloseTo(MOTOR.total_impulse_ns, -1); // within ±5 N·s
    expect(Math.abs(r.totalImpulse / MOTOR.total_impulse_ns - 1)).toBeLessThan(0.01);
    expect(r.ignitionDelay!).toBeGreaterThan(0.2);
    expect(r.specificImpulse!).toBeGreaterThan(100);
    // The live integral the readout shows agrees with the reduction.
    expect(c.tel.impulse / r.totalImpulse).toBeGreaterThan(0.97);
    expect(c.tel.decodeErrors + c.tel.dropped).toBe(0);
    expect(c.tel.rateHz).toBeCloseTo(80, 0);
  });

  it('disarms when the console stops sending heartbeats', () => {
    const c = new Console(new Bench());
    c.bench.setKey(true);
    c.run(0.3);
    c.send(Cmd.ARM);
    c.run(0.3);
    c.heartbeat = false;
    c.run(1);
    expect(c.tel.events.at(-1)).toMatchObject({ from: State.ARMED, to: State.SAFE, reason: Reason.HEARTBEAT_LOST });
  });

  it('refuses to arm without the key and never closes the relay', () => {
    const c = new Console(new Bench());
    c.send(Cmd.ARM);
    c.run(0.2);
    c.send(Cmd.FIRE);
    c.run(4);
    expect(c.tel.events.map((e) => e.reason)).toEqual([Reason.REFUSED_KEY, Reason.REFUSED_STATE]);
    expect(c.tel.ring.flags.some((f) => (f & Flag.RELAY) !== 0)).toBe(false);
  });

  it('tares a static load and needs a reload before a second burn', () => {
    const c = new Console(new Bench());
    c.bench.loadN = 19.6;
    c.run(0.5);
    c.send(Cmd.TARE);
    c.run(1);
    expect(Math.abs(c.tel.thrust)).toBeLessThan(0.1);
    c.bench.loadN = 0;
    c.fire();
    expect(() => c.bench.reload()).toThrow(/key off/);
    c.bench.setKey(false);
    c.run(0.2);
    c.bench.reload();
    c.bench.setIgniter(true);
    expect(c.bench.view()).toMatchObject({ motorLoaded: true, igniter: true });
  });

  it('locks out on an unplugged thermocouple', () => {
    const c = new Console(new Bench());
    c.bench.setThermocouple(false);
    c.run(0.5);
    expect(c.tel.state).toBe(State.LOCKOUT);
    expect(c.tel.flags & Flag.TC_FAULT).toBeTruthy();
  });

  it('resumes calmly after a long background pause', () => {
    const b = new Bench();
    b.advance(1000);
    const burst = b.advance(60_000);
    // At most ~2 s of frames, not a minute's worth.
    expect(burst.length).toBeLessThan(2.2 * 80 * 20);
  });
});

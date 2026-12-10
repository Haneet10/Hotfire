// The simulated test stand, running in the browser. A port of hotfire/bench.py (the
// interactive stand) and hotfire/simulate.py's StandPhysics. It speaks the real wire
// protocol: it takes COMMAND/CALIBRATE bytes and returns HELLO/SAMPLE/EVENT bytes, so
// the dashboard cannot tell it from a board on USB. The motor's thrust and pressure
// curves come from the Python ballistics model (src/data/stand.json), not from here.

import data from './data/stand.json';
import { Cmd, Interlock, Reason, State } from './interlock';
import { encode, Flag, PROTOCOL_VERSION, StreamDecoder, type Frame } from './protocol';

export const MOTOR = data.motor;
export const SENSORS = data.sensors;
const HELLO_PERIOD_MS = 1000;
const TARE_SAMPLES = 40;
const TC_FAULT_AFTER_MS = 300;

/** Small, fast, seedable PRNG (mulberry32) with Box-Muller normals. */
export class Rng {
  private spare: number | null = null;
  constructor(private s: number) {}
  uniform(): number {
    this.s = (this.s + 0x6d2b79f5) | 0;
    let t = this.s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  }
  normal(mu = 0, sigma = 1): number {
    if (this.spare !== null) {
      const z = this.spare;
      this.spare = null;
      return mu + sigma * z;
    }
    const u = Math.max(this.uniform(), 1e-12);
    const v = this.uniform();
    const r = Math.sqrt(-2 * Math.log(u));
    this.spare = r * Math.sin(2 * Math.PI * v);
    return mu + sigma * r * Math.cos(2 * Math.PI * v);
  }
}

const interp = (curve: number[], tb: number): number => {
  const x = tb / MOTOR.dt_s;
  const i = Math.floor(x);
  if (i < 0 || i >= curve.length - 1) return i === curve.length - 1 ? curve[i] : 0;
  return curve[i] + (curve[i + 1] - curve[i]) * (x - i);
};

/** Motor, case heating and sensor models: StandPhysics in hotfire/simulate.py. */
class Physics {
  readonly burnLen = (MOTOR.thrust_n.length - 1) * MOTOR.dt_s;
  ignitionS = NaN;
  caseC = SENSORS.ambient_c;
  tempQ = Math.round(SENSORS.ambient_c * 4);
  tcFault = false;
  private wallC = SENSORS.ambient_c;
  private rough = 0;
  private nextTcS = 0;

  constructor(private readonly rng: Rng) {}

  ignite(relayOnS: number): void {
    this.ignitionS = relayOnS + SENSORS.ignition_delay_s;
  }

  burning(tS: number): boolean {
    const tb = tS - this.ignitionS;
    return tb >= 0 && tb <= this.burnLen;
  }

  step(tS: number, dt: number): number {
    const tb = Number.isNaN(this.ignitionS) ? -1 : tS - this.ignitionS;
    const on = tb >= 0 && tb <= this.burnLen;
    const thrust = on ? interp(MOTOR.thrust_n, tb) : 0;
    const pc = on ? interp(MOTOR.pressure_mpa, tb) : 0;
    this.wallC += dt * (25 * Math.max(pc - 0.1, 0) - (this.wallC - this.caseC) / 2.5);
    this.caseC += dt * ((this.wallC - this.caseC) / 2.5 - (this.caseC - SENSORS.ambient_c) / 120);
    if (tS >= this.nextTcS) {
      const reading = Math.round((this.caseC + this.rng.normal(0, 0.12)) * 4);
      if (!this.tcFault) this.tempQ = reading;
      this.nextTcS += 1 / SENSORS.tc_hz;
    }
    return thrust;
  }

  loadRaw(thrust: number, staticN: number): number {
    const a = 0.35;
    this.rough = (1 - a) * this.rough + a * this.rng.normal();
    const force = thrust * (1 + SENSORS.roughness * this.rough * 1.8) + staticN;
    const raw = SENSORS.zero_offset + force * SENSORS.counts_per_newton + this.rng.normal(0, SENSORS.adc_noise_counts);
    return Math.max(-(1 << 23), Math.min((1 << 23) - 1, Math.round(raw)));
  }
}

export interface BenchView {
  key: boolean;
  igniter: boolean;
  motorLoaded: boolean;
  tcUnplugged: boolean;
  state: State;
  burning: boolean;
}

export class BenchError extends Error {}

export const calibrationValid = (cpn: number, zero: number): boolean => {
  const m = Math.abs(cpn);
  return m >= 1 && m <= 1e6 && zero > -(1 << 23) && zero < 1 << 23;
};

/** An ESP32 on a virtual bench. Feed it host bytes, advance it, collect board bytes. */
export class Bench {
  key = false;
  igniter = true;
  tcUnplugged = false;
  loadN = 0;
  motorLoaded = true;
  nowMs = 0;
  countsPerNewton = SENSORS.counts_per_newton;
  zeroOffset = SENSORS.zero_offset;

  private readonly lock = new Interlock(data.interlock);
  private phys: Physics;
  private readonly rx = new StreamDecoder();
  private pending: Frame[] = [];
  private out: Uint8Array[] = [];
  private seq = 0;
  private nextHelloMs = HELLO_PERIOD_MS;
  private nextSampleUs = Math.round(1e6 / SENSORS.sample_hz);
  private tareLeft = 0;
  private tareSum = 0;
  private relayOnS = NaN;
  private tcBadSinceMs: number | null = null;

  constructor(seed = 7) {
    this.phys = new Physics(new Rng(seed));
    this.hello();
  }

  get state(): State {
    return this.lock.state;
  }
  get relay(): boolean {
    return this.lock.relay && this.key;
  }
  get tcFault(): boolean {
    return this.tcBadSinceMs !== null && this.nowMs - this.tcBadSinceMs >= TC_FAULT_AFTER_MS;
  }
  get burning(): boolean {
    return this.phys.burning(this.nowMs / 1000);
  }
  view(): BenchView {
    return {
      key: this.key,
      igniter: this.igniter,
      motorLoaded: this.motorLoaded,
      tcUnplugged: this.tcUnplugged,
      state: this.state,
      burning: this.burning,
    };
  }

  // ---- the operator's hands
  setKey(on: boolean): void {
    this.key = on;
  }
  setIgniter(connected: boolean): void {
    if (connected && this.state !== State.SAFE) throw new BenchError('Connect igniters only with the stand SAFE.');
    this.igniter = connected;
  }
  setThermocouple(plugged: boolean): void {
    this.tcUnplugged = !plugged;
  }
  reload(): void {
    if (this.key) throw new BenchError('Turn the arm key off before approaching the stand.');
    if (this.state !== State.SAFE || this.burning) throw new BenchError('Wait until the stand is SAFE and the motor has burned out.');
    this.phys.ignitionS = NaN;
    this.motorLoaded = true;
  }

  // ---- host link
  receive(bytes: Uint8Array): void {
    for (const f of this.rx.feed(bytes)) if (f.type === 'command' || f.type === 'calibrate') this.pending.push(f);
  }

  advance(toMs: number): Uint8Array {
    // Never simulate more than 2 s in one call: a backgrounded tab resumes calmly.
    if (toMs - this.nowMs > 2000) {
      this.nowMs = toMs - 2000;
      const period = Math.round(1e6 / SENSORS.sample_hz);
      const behind = this.nowMs * 1000 - this.nextSampleUs;
      if (behind > 0) this.nextSampleUs += Math.ceil(behind / period) * period;
      while (this.nextHelloMs < this.nowMs) this.nextHelloMs += HELLO_PERIOD_MS;
    }
    while (this.nowMs < toMs) {
      this.nowMs++;
      this.tick();
    }
    let n = 0;
    for (const b of this.out) n += b.length;
    const all = new Uint8Array(n);
    let o = 0;
    for (const b of this.out) {
      all.set(b, o);
      o += b.length;
    }
    this.out = [];
    return all;
  }

  // ---- device
  private send(f: Frame): void {
    this.out.push(encode(f));
  }
  private nextSeq(): number {
    this.seq = (this.seq + 1) & 0xffff;
    return this.seq;
  }
  private tUs(): number {
    return (this.nowMs * 1000) >>> 0;
  }
  private hello(): void {
    this.send({
      type: 'hello',
      seq: this.nextSeq(),
      tUs: this.tUs(),
      protocol: PROTOCOL_VERSION,
      sampleHz: SENSORS.sample_hz,
      countsPerNewton: this.countsPerNewton,
      zeroOffset: this.zeroOffset,
    });
  }
  private event(src: State, dst: State, reason: Reason): void {
    this.send({ type: 'event', seq: this.nextSeq(), tUs: this.tUs(), from: src, to: dst, reason });
  }
  private stepLock(cmd: Cmd): void {
    const tS = this.nowMs / 1000;
    for (const tr of this.lock.step({ nowMs: this.nowMs, key: this.key, continuity: this.igniter, fault: this.tcFault, cmd })) {
      this.event(tr.src, tr.dst, tr.reason);
      if (tr.dst === State.FIRING) {
        this.relayOnS = tS;
        if (this.igniter && this.motorLoaded) {
          this.phys.ignite(tS);
          this.motorLoaded = false;
        }
      }
    }
  }
  private handle(f: Frame): boolean {
    if (f.type === 'calibrate') {
      if (this.state !== State.SAFE) this.event(this.state, this.state, Reason.REFUSED_STATE);
      else if (!calibrationValid(f.countsPerNewton, f.zeroOffset)) this.event(this.state, this.state, Reason.REFUSED_VALUE);
      else {
        this.countsPerNewton = f.countsPerNewton;
        this.zeroOffset = f.zeroOffset;
        this.tareLeft = 0;
        this.hello();
      }
      return false;
    }
    if (f.type !== 'command' || f.command < 1 || f.command > 6) return false;
    if (f.command === Cmd.TARE) {
      if (this.state !== State.SAFE) this.event(this.state, this.state, Reason.REFUSED_STATE);
      else if (this.tareLeft === 0) {
        this.tareLeft = TARE_SAMPLES;
        this.tareSum = 0;
      }
    }
    this.stepLock(f.command);
    return true;
  }
  private tick(): void {
    const tMs = this.nowMs;
    const tS = tMs / 1000;
    if (!Number.isNaN(this.relayOnS) && this.igniter && tS >= this.relayOnS + SENSORS.continuity_open_s) this.igniter = false;
    if (this.tcUnplugged) this.tcBadSinceMs ??= tMs;
    else this.tcBadSinceMs = null;
    this.phys.tcFault = this.tcUnplugged;

    let commanded = false;
    const pending = this.pending;
    this.pending = [];
    for (const f of pending) commanded = this.handle(f) || commanded;
    if (!commanded) this.stepLock(Cmd.NONE);
    if (this.state !== State.FIRING) this.relayOnS = NaN;

    const thrust = this.phys.step(tS, 1e-3);
    while (this.nextSampleUs <= tMs * 1000) {
      const raw = this.phys.loadRaw(thrust, this.loadN);
      if (this.tareLeft > 0) {
        this.tareSum += raw;
        if (--this.tareLeft === 0) {
          const half = this.tareSum >= 0 ? TARE_SAMPLES / 2 : -TARE_SAMPLES / 2;
          this.zeroOffset = Math.trunc((this.tareSum + half) / TARE_SAMPLES);
          this.hello();
        }
      }
      this.send({
        type: 'sample',
        seq: this.nextSeq(),
        tUs: this.nextSampleUs >>> 0,
        loadRaw: raw,
        tempQ: this.phys.tempQ,
        state: this.state,
        flags: this.flags(),
      });
      this.nextSampleUs += Math.round(1e6 / SENSORS.sample_hz);
    }
    if (tMs >= this.nextHelloMs) {
      this.hello();
      this.nextHelloMs += HELLO_PERIOD_MS;
    }
  }
  private flags(): number {
    let f = 0;
    if (this.key) f |= Flag.KEY;
    if (this.igniter) f |= Flag.CONTINUITY;
    if (this.relay) f |= Flag.RELAY;
    if (this.tcFault) f |= Flag.TC_FAULT;
    if (this.lock.heartbeatOk(this.nowMs)) f |= Flag.HEARTBEAT;
    return f;
  }
}

// Everything the console knows about the stand, assembled from decoded frames.
// Sources (simulator, bridge, Web Serial) only deliver bytes; this is the one place
// that turns them into calibrated channels, interlock state, events and burn reports.

import { analyze, type BurnReport } from './analysis';
import type { Capture } from './capture';
import { Reason, State } from './interlock';
import { Flag, StreamDecoder, Unwrapper, type Frame, type Hello } from './protocol';

const CAP = 80 * 180; // three minutes at 80 SPS

export interface LogEvent {
  t: number;
  from: State;
  to: State;
  reason: Reason;
}

/** Fixed-capacity ring of samples, oldest first when iterated. */
export class Ring {
  readonly t = new Float64Array(CAP);
  readonly thrust = new Float32Array(CAP);
  readonly temp = new Float32Array(CAP);
  readonly flags = new Uint8Array(CAP);
  head = 0;
  size = 0;
  push(t: number, thrust: number, temp: number, flags: number): void {
    const i = this.head;
    this.t[i] = t;
    this.thrust[i] = thrust;
    this.temp[i] = temp;
    this.flags[i] = flags;
    this.head = (i + 1) % CAP;
    if (this.size < CAP) this.size++;
  }
  /** Index of the k-th sample from the oldest. */
  at(k: number): number {
    return (this.head - this.size + k + CAP) % CAP;
  }
  clear(): void {
    this.head = this.size = 0;
  }
}

export class Telemetry {
  readonly ring = new Ring();
  readonly events: LogEvent[] = [];
  hello: Hello | null = null;
  state: State = State.SAFE;
  flags = 0;
  thrust = 0;
  temp: number | null = null;
  lastT = 0;
  /** Wall-clock time (performance.now) the last sample arrived, for smooth scrolling. */
  lastArrival = 0;
  peak = 0;
  impulse = 0;
  fireT: number | null = null;
  report: BurnReport | null = null;
  /** The samples and events of the last reduced burn, for the report view. */
  lastBurn: Capture | null = null;
  reportError: string | null = null;
  decodeErrors = 0;
  dropped = 0;
  rateHz = 0;
  propellantMassKg: number | null = null;

  private dec = new StreamDecoder();
  private ut = new Unwrapper(32);
  private us = new Unwrapper(16);
  private lastSeq: number | null = null;
  private baseline = 0;
  private analyseAt: number | null = null;
  private rateWindow: number[] = [];
  private listeners = new Set<(e: LogEvent) => void>();
  private reportListeners = new Set<() => void>();

  onEvent(fn: (e: LogEvent) => void): void {
    this.listeners.add(fn);
  }
  onReport(fn: () => void): void {
    this.reportListeners.add(fn);
  }

  reset(): void {
    this.ring.clear();
    this.events.length = 0;
    this.hello = null;
    this.state = State.SAFE;
    this.flags = 0;
    this.thrust = this.peak = this.impulse = 0;
    this.temp = null;
    this.fireT = null;
    this.dec = new StreamDecoder();
    this.ut = new Unwrapper(32);
    this.us = new Unwrapper(16);
    this.lastSeq = null;
    this.decodeErrors = this.dropped = 0;
    this.rateWindow = [];
  }

  feed(bytes: Uint8Array, now = performance.now()): void {
    const frames = this.dec.feed(bytes);
    this.decodeErrors = this.dec.errors;
    for (const f of frames) this.frame(f, now);
  }

  get calibrated(): boolean {
    return this.hello !== null;
  }
  flag(bit: number): boolean {
    return (this.flags & bit) !== 0;
  }

  private frame(f: Frame, now: number): void {
    const seq = this.us.next(f.seq);
    if (this.lastSeq !== null && seq > this.lastSeq + 1) this.dropped += seq - this.lastSeq - 1;
    this.lastSeq = seq;
    const t = this.ut.next(f.tUs) / 1e6;
    if (f.type === 'hello') {
      this.hello = f;
    } else if (f.type === 'event') {
      const e: LogEvent = { t, from: f.from, to: f.to, reason: f.reason };
      this.events.push(e);
      if (this.events.length > 200) this.events.shift();
      if (f.to === State.FIRING && f.from !== f.to) this.startBurn(t);
      if (f.from === State.FIRING && f.to !== State.FIRING) this.analyseAt = t + 2.5;
      for (const fn of this.listeners) fn(e);
    } else if (f.type === 'sample') {
      const h = this.hello;
      const thrust = h ? (f.loadRaw - h.zeroOffset) / h.countsPerNewton : 0;
      const temp = f.flags & Flag.TC_FAULT ? NaN : f.tempQ / 4;
      if (this.fireT !== null && t > this.fireT && this.ring.size) {
        const prev = this.ring.at(this.ring.size - 1);
        const dt = t - this.ring.t[prev];
        if (dt > 0 && dt < 0.1) {
          const a = this.ring.thrust[prev] - this.baseline;
          this.impulse += 0.5 * Math.max(0, a + thrust - this.baseline) * dt;
        }
        this.peak = Math.max(this.peak, thrust - this.baseline);
      }
      this.ring.push(t, thrust, temp, f.flags);
      this.state = f.state;
      this.flags = f.flags;
      this.thrust = thrust;
      if (!Number.isNaN(temp)) this.temp = temp;
      this.lastT = t;
      this.lastArrival = now;
      this.rateWindow.push(t);
      while (this.rateWindow.length > 1 && t - this.rateWindow[0] > 2) this.rateWindow.shift();
      const w = this.rateWindow;
      this.rateHz = w.length > 1 ? (w.length - 1) / (w[w.length - 1] - w[0]) : 0;
      if (this.analyseAt !== null && t >= this.analyseAt) {
        this.analyseAt = null;
        this.reduce();
      }
    }
  }

  private startBurn(t: number): void {
    this.fireT = t;
    this.peak = 0;
    this.impulse = 0;
    // Baseline: median of the last second before the relay closed.
    const xs: number[] = [];
    for (let k = this.ring.size - 1; k >= 0; k--) {
      const i = this.ring.at(k);
      if (this.ring.t[i] < t - 1) break;
      xs.push(this.ring.thrust[i]);
    }
    xs.sort((a, b) => a - b);
    this.baseline = xs.length ? xs[xs.length >> 1] : 0;
  }

  /** Reduce the burn: the samples from 3 s before the relay closed to now. */
  reduce(): void {
    if (this.fireT === null) return;
    const t: number[] = [];
    const f: number[] = [];
    const temp: number[] = [];
    for (let k = 0; k < this.ring.size; k++) {
      const i = this.ring.at(k);
      if (this.ring.t[i] < this.fireT - 3) continue;
      t.push(this.ring.t[i]);
      f.push(this.ring.thrust[i]);
      temp.push(this.ring.temp[i]);
    }
    const fireT = this.fireT;
    this.lastBurn = {
      name: `live-fire-${new Date().toTimeString().slice(0, 5).replace(':', '')}`,
      origin: 'live',
      t,
      thrust: f,
      temp,
      events: this.events.filter((e) => e.t >= fireT - 12),
      hello: this.hello,
      fireTime: fireT,
      decodeErrors: this.decodeErrors,
      dropped: this.dropped,
      calibrated: this.hello !== null,
    };
    try {
      this.report = analyze({ t, thrust: f, temp, fireTime: this.fireT }, this.propellantMassKg);
      this.reportError = null;
    } catch (err) {
      this.report = null;
      this.reportError = (err as Error).message.startsWith('no burn') ? 'The relay closed but nothing burned (no motor, or no igniter).' : (err as Error).message;
    }
    for (const fn of this.reportListeners) fn();
  }
}

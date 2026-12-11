// A complete static-fire record, from any of three places: the live stand (the
// telemetry ring), a raw serial capture (.bin, the bytes `hotfire record` saves), or
// a calibrated CSV export (`hotfire decode`). Port of hotfire/capture.py.

import { Reason, State } from './interlock';
import { Flag, StreamDecoder, Unwrapper, type Frame, type Hello } from './protocol';
import type { LogEvent } from './telemetry';

export type Origin = 'live' | 'file' | 'sample';

export interface Capture {
  name: string;
  origin: Origin;
  t: number[];
  /** N, using the device calibration (or raw counts when uncalibrated) */
  thrust: number[];
  /** deg C, NaN while the thermocouple is faulted */
  temp: number[];
  events: LogEvent[];
  hello: Hello | null;
  /** record time the relay first closed */
  fireTime: number | null;
  decodeErrors: number;
  dropped: number;
  calibrated: boolean;
}

export function sampleRate(c: Capture): number {
  const n = c.t.length;
  return n > 1 ? (n - 1) / (c.t[n - 1] - c.t[0]) : NaN;
}

function fireTimeOf(events: LogEvent[], t: number[], relay: boolean[]): number | null {
  for (const e of events) if (e.to === State.FIRING && e.from !== e.to) return e.t;
  const i = relay.indexOf(true);
  return i >= 0 ? t[i] : null;
}

/** Assemble a capture from decoded frames (hotfire.capture.from_frames). */
export function fromFrames(frames: Iterable<Frame>, name: string, origin: Origin, decodeErrors = 0): Capture {
  const ut = new Unwrapper(32);
  const us = new Unwrapper(16);
  let hello: Hello | null = null;
  let lastSeq: number | null = null;
  let dropped = 0;
  const t: number[] = [];
  const raw: number[] = [];
  const temp: number[] = [];
  const relay: boolean[] = [];
  const events: LogEvent[] = [];
  for (const f of frames) {
    const seq = us.next(f.seq);
    if (lastSeq !== null && seq > lastSeq + 1) dropped += seq - lastSeq - 1;
    lastSeq = seq;
    const ts = ut.next(f.tUs) / 1e6;
    if (f.type === 'hello') hello ??= f;
    else if (f.type === 'event') events.push({ t: ts, from: f.from, to: f.to, reason: f.reason });
    else if (f.type === 'sample') {
      t.push(ts);
      raw.push(f.loadRaw);
      temp.push(f.flags & Flag.TC_FAULT ? NaN : f.tempQ / 4);
      relay.push((f.flags & Flag.RELAY) !== 0);
    }
  }
  if (!t.length) throw new Error('This file has no sensor samples in it. Is it a Hotfire capture?');
  let thrust: number[];
  if (hello) {
    const h = hello;
    thrust = raw.map((r) => (r - h.zeroOffset) / h.countsPerNewton);
  } else {
    const head = raw.slice(0, Math.max(1, Math.floor(raw.length / 20))).sort((a, b) => a - b);
    const m = head.length >> 1;
    const zero = head.length % 2 ? head[m] : (head[m - 1] + head[m]) / 2;
    thrust = raw.map((r) => r - zero);
  }
  return { name, origin, t, thrust, temp, events, hello, fireTime: fireTimeOf(events, t, relay), decodeErrors, dropped, calibrated: hello !== null };
}

/** Decode a raw serial capture (.bin). */
export function fromWire(bytes: Uint8Array, name: string, origin: Origin = 'file'): Capture {
  const dec = new StreamDecoder();
  const frames = dec.feed(bytes);
  return fromFrames(frames, name, origin, dec.errors);
}

/** Read a CSV written by `hotfire decode` / `hotfire record` (or any CSV with t_s and thrust_N). */
export function fromCsv(text: string, name: string): Capture {
  const events: LogEvent[] = [];
  const rows: string[][] = [];
  let header: string[] | null = null;
  for (const line of text.split(/\r?\n/)) {
    if (line.startsWith('# event')) {
      const p = line.trim().split(/\s+/);
      const ev = {
        t: Number(p[2].split('=')[1]),
        from: State[p[3] as keyof typeof State],
        to: State[p[4] as keyof typeof State],
        reason: Reason[p[5] as keyof typeof Reason],
      };
      if ([ev.t, ev.from, ev.to, ev.reason].every((x) => x !== undefined && !Number.isNaN(x))) events.push(ev);
    } else if (line.startsWith('#') || !line.trim()) continue;
    else if (!header) header = line.split(',').map((s) => s.trim());
    else rows.push(line.split(','));
  }
  if (!header || !header.includes('t_s') || !header.includes('thrust_N')) throw new Error(`${name} needs at least the columns t_s and thrust_N.`);
  if (!rows.length) throw new Error(`${name} has a header but no data rows.`);
  const col = (k: string) => header!.indexOf(k);
  const it = col('t_s');
  const iF = col('thrust_N');
  const iT = col('temp_C');
  const iR = col('relay');
  const t = rows.map((r) => Number(r[it]));
  const thrust = rows.map((r) => Number(r[iF]));
  if (t.some(Number.isNaN) || thrust.some(Number.isNaN)) throw new Error(`${name} has rows that are not numbers.`);
  const temp = rows.map((r) => (iT >= 0 && r[iT] !== '' ? Number(r[iT]) : NaN));
  const relay = rows.map((r) => iR >= 0 && r[iR]?.trim() === '1');
  return { name, origin: 'file', t, thrust, temp, events, hello: null, fireTime: fireTimeOf(events, t, relay), decodeErrors: 0, dropped: 0, calibrated: true };
}

/** Pick the parser by content: CSV text starts with '#' or the header, wire bytes do not. */
export function fromFile(bytes: Uint8Array, name: string): Capture {
  if (/\.csv$/i.test(name)) return fromCsv(new TextDecoder().decode(bytes), name);
  return fromWire(bytes, name);
}

/** The calibrated channels as CSV, the same layout as hotfire.capture.write_csv. */
export function toCsv(c: Capture): string {
  const out: string[] = [];
  if (c.hello) out.push(`# hotfire protocol=${c.hello.protocol} sample_hz=${c.hello.sampleHz} counts_per_newton=${c.hello.countsPerNewton.toFixed(4)} zero_offset=${c.hello.zeroOffset}`);
  for (const e of c.events) out.push(`# event t_s=${e.t.toFixed(4)} ${State[e.from]} ${State[e.to]} ${Reason[e.reason]}`);
  out.push('t_s,thrust_N,temp_C');
  for (let i = 0; i < c.t.length; i++) out.push(`${c.t[i].toFixed(6)},${c.thrust[i].toFixed(4)},${Number.isNaN(c.temp[i]) ? '' : c.temp[i].toFixed(2)}`);
  return out.join('\n') + '\n';
}

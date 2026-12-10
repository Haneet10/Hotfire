import { describe, expect, it } from 'vitest';
import { analyze, impulseClass } from '../src/analysis';
import { State } from '../src/interlock';
import { StreamDecoder, Unwrapper } from '../src/protocol';
import { readRepo, readRepoBytes } from './golden';

const report = JSON.parse(readRepo('web/test/fixtures/sim-report.json'));

/** Decode the fixture capture the same way hotfire.capture.from_wire does. */
function decodeCapture() {
  const frames = new StreamDecoder().feed(readRepoBytes('web/test/fixtures/sim.bin'));
  const ut = new Unwrapper(32);
  const t: number[] = [];
  const thrust: number[] = [];
  const temp: number[] = [];
  let hello: { countsPerNewton: number; zeroOffset: number } | null = null;
  let fireTime: number | null = null;
  for (const f of frames) {
    const ts = ut.next(f.tUs) / 1e6;
    if (f.type === 'hello') hello ??= f;
    else if (f.type === 'event' && f.to === State.FIRING && f.from !== f.to) fireTime ??= ts;
    else if (f.type === 'sample' && hello) {
      t.push(ts);
      thrust.push((f.loadRaw - hello.zeroOffset) / hello.countsPerNewton);
      temp.push(f.tempQ / 4);
    }
  }
  return { t, thrust, temp, fireTime };
}

describe('burn analysis', () => {
  it('reproduces the Python report on the same capture', () => {
    const r = analyze(decodeCapture(), 0.152919);
    expect(r.designation).toBe(report.designation);
    expect(r.totalImpulse).toBeCloseTo(report.total_impulse, 6);
    expect(r.burnTime).toBeCloseTo(report.burn_time, 9);
    expect(r.peakThrust).toBeCloseTo(report.peak_thrust, 6);
    expect(r.ignitionDelay!).toBeCloseTo(report.ignition_delay, 9);
    expect(r.peakTemp).toBe(report.peak_temp);
    expect(r.motorClass.fraction * 100).toBeCloseTo(report.class_percent, 6);
  });

  it('classifies impulse like NFPA 1125', () => {
    expect(impulseClass(171).letter).toBe('H');
    expect(impulseClass(160).letter).toBe('G');
    expect(impulseClass(160.01).letter).toBe('H');
    expect(impulseClass(0.5).letter).toBe('1/4A');
    expect(impulseClass(2.5).letter).toBe('A');
  });

  it('reduces an exact triangle pulse', () => {
    const t = Array.from({ length: 401 }, (_, i) => i * 0.01);
    const f = t.map((x) => (x < 1 ? 0 : x < 2 ? 100 * (x - 1) : x < 3 ? 100 * (3 - x) : 0));
    const r = analyze({ t, thrust: f, fireTime: 0.9 });
    // Burn window cuts the 5 % tails: 100 * (1 - 0.05^2) = 99.75 N·s.
    expect(r.totalImpulse).toBeCloseTo(99.75, 6);
    expect(r.burnTime).toBeCloseTo(1.9, 9);
  });
});

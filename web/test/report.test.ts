import { describe, expect, it } from 'vitest';
import { analyze } from '../src/analysis';
import { fromCsv, fromWire, toCsv } from '../src/capture';
import { buildReport, compare, engFromCapture, engImpulse, engText, prediction, simplify, thin } from '../src/report';
import { MOTOR } from '../src/stand';
import { readRepo, readRepoBytes } from './golden';

const py = JSON.parse(readRepo('web/test/fixtures/sim-report.json'));
const capture = () => fromWire(readRepoBytes('web/test/fixtures/sim.bin'), 'h127-simulated.bin', 'sample');
const caseInfo = { odMm: MOTOR.case_od_mm, lengthMm: MOTOR.case_length_mm, hardwareKg: MOTOR.hardware_mass_kg };
const series = (c: ReturnType<typeof capture>) => ({ t: c.t, thrust: c.thrust, temp: c.temp, fireTime: c.fireTime });

describe('capture loading', () => {
  it('decodes the fixture like hotfire.capture.from_wire', () => {
    const c = capture();
    expect(c.calibrated).toBe(true);
    expect(c.decodeErrors).toBe(0);
    expect(c.events.length).toBe(4);
    const r = analyze(series(c), MOTOR.propellant_mass_kg);
    expect(r.designation).toBe(py.designation);
    expect(r.totalImpulse).toBeCloseTo(py.total_impulse, 6);
    expect(r.ignitionDelay!).toBeCloseTo(py.ignition_delay, 9);
  });

  it('round-trips through CSV with the events', () => {
    const c = capture();
    const back = fromCsv(toCsv(c), 'run.csv');
    expect(back.t.length).toBe(c.t.length);
    expect(back.fireTime).toBeCloseTo(c.fireTime!, 4);
    expect(analyze(series(back)).totalImpulse).toBeCloseTo(analyze(series(c)).totalImpulse, 2);
  });

  it('explains files it cannot read', () => {
    expect(() => fromWire(new TextEncoder().encode('hello world'), 'x.bin')).toThrow(/no sensor samples/);
    expect(() => fromCsv('a,b\n1,2\n', 'x.csv')).toThrow(/t_s and thrust_N/);
    expect(() => fromCsv('t_s,thrust_N\n', 'x.csv')).toThrow(/no data rows/);
  });
});

describe('measured vs predicted', () => {
  it('reproduces the Python comparison on the same capture', () => {
    const c = capture();
    const rep = analyze(series(c), MOTOR.propellant_mass_kg);
    const pred = prediction(MOTOR.thrust_n, MOTOR.dt_s);
    expect(pred.totalImpulse).toBeCloseTo(py.compare.predicted_impulse, 9);
    expect(pred.burnTime).toBeCloseTo(py.compare.predicted_burn_time, 9);
    const cmp = compare(c, rep, pred);
    expect(cmp.t.length).toBe(py.compare.points);
    expect(cmp.lag).toBeCloseTo(py.compare.lag, 12);
    expect(cmp.shift).toBeCloseTo(py.compare.shift, 9);
    expect(cmp.impulseRatio).toBeCloseTo(py.compare.impulse_ratio, 9);
    expect(cmp.peakRatio).toBeCloseTo(py.compare.peak_ratio, 9);
    expect(cmp.nrmse).toBeCloseTo(py.compare.nrmse, 9);
  });
});

describe('RASP .eng export', () => {
  it('writes the same file as hotfire report', () => {
    const c = capture();
    const rep = analyze(series(c), MOTOR.propellant_mass_kg);
    const eng = engFromCapture(c, rep, { caseInfo, propellantKg: MOTOR.propellant_mass_kg });
    expect(engText(eng)).toBe(readRepo('web/test/fixtures/sim.eng'));
    expect(engImpulse(eng)).toBeCloseTo(rep.totalImpulse, 0);
  });

  it('thins with Ramer-Douglas-Peucker', () => {
    const t = Array.from({ length: 11 }, (_, i) => i / 10);
    expect(simplify(t, t.map((x) => 2 * x), 1e-9)).toEqual([0, 10]);
    expect(simplify(t, t.map((x) => 1 - Math.abs(x - 0.5)), 1e-9)).toEqual([0, 5, 10]);
    const tt = Array.from({ length: 400 }, (_, i) => (2 * i) / 399);
    const ff = tt.map((x) => 100 + 10 * Math.sin(7 * x));
    const idx = thin(tt, ff, 20);
    expect(idx.length).toBeLessThanOrEqual(20);
    expect(idx[0]).toBe(0);
    expect(idx[idx.length - 1]).toBe(399);
  });

  it('builds a full report, and flags an unknown case size without a model', () => {
    const full = buildReport(capture(), { pred: prediction(MOTOR.thrust_n, MOTOR.dt_s), propellantKg: MOTOR.propellant_mass_kg, caseInfo });
    expect(full.comparison).not.toBeNull();
    expect(full.burn.specificImpulse).toBeCloseTo(py.specific_impulse, 2);
    const bare = buildReport(capture(), null);
    expect(bare.comparison).toBeNull();
    expect(bare.eng.diameterMm).toBe(0);
    expect(bare.eng.comments.at(-1)).toMatch(/case size unknown/);
  });
});

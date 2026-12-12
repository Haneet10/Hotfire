import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { allStepIds, loadTicks, PHASES, progress, saveTicks } from '../src/checklist';
import { bomCsv } from '../src/hardware';
import { hardwareDocBlocks, spliceBlocks } from '../src/hwdoc';
import { G0, sizeCell } from '../src/sizing';
import stand from '../src/data/stand.json';
import { BOM, parsePinsHeader, PINS, wiringSvg } from '../src/wiring';

const header = readFileSync(new URL('../../firmware/include/pins.h', import.meta.url), 'utf8');

describe('wiring', () => {
  it('every GPIO in the pin table matches firmware/include/pins.h', () => {
    const fw = parsePinsHeader(header);
    expect(fw.size).toBe(PINS.length);
    for (const p of PINS) expect(fw.get(p.define), p.define).toBe(p.gpio);
  });

  it('uses each GPIO once', () => {
    expect(new Set(PINS.map((p) => p.gpio)).size).toBe(PINS.length);
  });

  it('draws every signal as a traceable net with its pin label', () => {
    const svg = wiringSvg();
    for (const p of PINS) {
      expect(svg).toContain(`data-net="${p.net}"`);
      expect(svg).toContain(`>IO${p.gpio}<`);
    }
  });

  it('standalone export carries its own colours and no CSS variables', () => {
    for (const theme of ['dark', 'light'] as const) {
      const svg = wiringSvg({ standalone: theme });
      expect(svg.startsWith('<svg xmlns="http://www.w3.org/2000/svg"')).toBe(true);
      expect(svg).not.toContain('var(--');
      expect(svg).toContain('<title');
    }
  });

  it('BOM references every part drawn on the sheet', () => {
    const refs = BOM.flatMap((p) => p.ref.split(/,\s*/));
    for (const r of ['U1', 'U2', 'U3', 'U4', 'LC1', 'TC1', 'K1', 'Q1', 'D1', 'D2', 'R1', 'R2', 'R3', 'R4', 'SW1', 'F1', 'BT1', 'J1']) expect(refs).toContain(r);
  });

  it('BOM CSV quotes commas and quotes', () => {
    const csv = bomCsv();
    const lines = csv.trim().split('\n');
    expect(lines[0]).toBe('Ref,Part,Spec,Qty,Why');
    expect(lines).toHaveLength(BOM.length + 1);
    expect(csv).toContain('"R2, R3"');
  });
});

describe('load-cell sizing', () => {
  it('counts per newton follow 2^24 · gain · S / F_cap', () => {
    const r = sizeCell({ capacityKg: 100, ratedMvPerV: 2 }, 135);
    expect(r.capacityN).toBeCloseTo(980.665, 3);
    expect(r.countsPerNewton).toBeCloseTo((2 ** 24 * 128 * 0.002) / 980.665, 6);
    expect(r.countsPerNewton).toBeCloseTo(4379.6, 1);
  });

  it('is ratiometric: excitation changes the noise floor, not the slope', () => {
    const a = sizeCell({ capacityKg: 50, ratedMvPerV: 2, excitationV: 4.3 }, 100);
    const b = sizeCell({ capacityKg: 50, ratedMvPerV: 2, excitationV: 3.3 }, 100);
    expect(a.countsPerNewton).toBeCloseTo(b.countsPerNewton, 9);
    expect(b.noiseN).toBeGreaterThan(a.noiseN);
    expect(b.noiseN / a.noiseN).toBeCloseTo(4.3 / 3.3, 9);
  });

  it('a 2 mV/V cell at full capacity uses 51.2 % of the gain-128 range', () => {
    expect(sizeCell({ capacityKg: 20, ratedMvPerV: 2 }, 50).capacityRange).toBeCloseTo(0.512, 9);
  });

  it("matches the simulated stand's calibration and noise", () => {
    // The sim's 4302 counts/N is a 100 kg cell at 1.965 mV/V; its 40-count ADC noise
    // sits just under the data sheet's 90 nV rms at 4.3 V AVDD (≈ 45 counts).
    const s = (stand.sensors.counts_per_newton * 100 * G0) / (2 ** 24 * 128) * 1000;
    expect(s).toBeGreaterThan(1.9);
    expect(s).toBeLessThan(2.1);
    const r = sizeCell({ capacityKg: 100, ratedMvPerV: s }, 135);
    expect(r.countsPerNewton).toBeCloseTo(stand.sensors.counts_per_newton, 6);
    expect(r.noiseCounts).toBeCloseTo(44.9, 1);
    expect(stand.sensors.adc_noise_counts / r.noiseCounts).toBeGreaterThan(0.8);
  });

  it('flags a cell too small for the motor and accepts the stand default', () => {
    const peak = Math.max(...stand.motor.thrust_n);
    expect(sizeCell({ capacityKg: 10, ratedMvPerV: 2 }, peak).verdict).toBe('undersized');
    expect(sizeCell({ capacityKg: 100, ratedMvPerV: 2 }, peak).verdict).toBe('ok');
    expect(sizeCell({ capacityKg: 20, ratedMvPerV: 2 }, peak).verdict).toBe('undersized');
  });

  it('refuses nonsense input', () => {
    expect(() => sizeCell({ capacityKg: 0, ratedMvPerV: 2 }, 10)).toThrow(RangeError);
    expect(() => sizeCell({ capacityKg: 10, ratedMvPerV: 2 }, Number.NaN)).toThrow(RangeError);
  });
});

describe('range checklist', () => {
  it('has unique step ids', () => {
    const ids = allStepIds();
    expect(new Set(ids).size).toBe(ids.length);
    expect(ids.length).toBe(22);
  });

  it('round-trips ticks and drops unknown or malformed entries', () => {
    const t = new Set(['setup.site', 'misfire.mf-wait']);
    expect(loadTicks(saveTicks(t))).toEqual(t);
    expect(loadTicks('["setup.site","gone.step",3]')).toEqual(new Set(['setup.site']));
    expect(loadTicks('{not json')).toEqual(new Set());
    expect(loadTicks('{"a":1}')).toEqual(new Set());
    expect(loadTicks(null)).toEqual(new Set());
  });

  it('counts progress per phase and overall', () => {
    const t = new Set(['misfire.mf-key', 'misfire.mf-wait', 'misfire.mf-one', 'before.law']);
    const misfire = PHASES.find((p) => p.id === 'misfire')!;
    expect(progress(t, misfire)).toEqual({ done: 3, total: 3 });
    expect(progress(t)).toEqual({ done: 4, total: 22 });
  });

  it('keeps the 60 s misfire wait from the NAR HPR code', () => {
    expect(JSON.stringify(PHASES)).toContain('60 seconds');
  });
});

describe('exported drawings', () => {
  it('assets/wiring-*.svg are up to date (npm run wiring)', () => {
    for (const theme of ['dark', 'light'] as const) {
      const file = readFileSync(new URL(`../../assets/wiring-${theme}.svg`, import.meta.url), 'utf8');
      expect(file).toBe(wiringSvg({ standalone: theme }) + '\n');
    }
  });

  it('docs/hardware.md tables are up to date (npm run wiring)', () => {
    const doc = readFileSync(new URL('../../docs/hardware.md', import.meta.url), 'utf8');
    expect(spliceBlocks(doc, hardwareDocBlocks())).toBe(doc);
    expect(doc).toContain('| 26 | Relay drive |');
  });
});

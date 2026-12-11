// Post-fire report maths, a port of hotfire/report.py: the model curve laid over the
// measured one (5 %-rise alignment, then a ±40 ms least-squares nudge for load-cell
// lag), and a RASP .eng thrust curve thinned with Ramer-Douglas-Peucker. The test
// suite checks both against the Python output for the same capture, byte for byte.

import { analyze, burnWindow, integrateWindow, THRESHOLD, type BurnReport } from './analysis';
import type { Capture } from './capture';

const SEARCH_S = 0.04;
const STEP_S = 0.001;
export const MAX_POINTS = 32;

export interface Prediction {
  t: Float64Array;
  thrust: Float64Array;
  totalImpulse: number;
  peakThrust: number;
  burnTime: number;
  averageThrust: number;
  /** 5 % rise, s from ignition */
  tStart: number;
}

export function prediction(thrust: ArrayLike<number>, dt: number): Prediction {
  const f = Float64Array.from(thrust);
  const t = Float64Array.from(f, (_, i) => i * dt);
  const { tStart, tEnd } = burnWindow(t, f, THRESHOLD);
  const I = integrateWindow(t, f, tStart, tEnd);
  let peak = 0;
  for (const x of f) peak = Math.max(peak, x);
  return { t, thrust: f, totalImpulse: I, peakThrust: peak, burnTime: tEnd - tStart, averageThrust: I / (tEnd - tStart), tStart };
}

/** np.interp with left = right = 0 on a uniform grid. */
function modelAt(p: Prediction, x: number): number {
  const dt = p.t[1] - p.t[0];
  const n = p.t.length;
  if (x < p.t[0] || x > p.t[n - 1]) return 0;
  const k = Math.min(Math.floor((x - p.t[0]) / dt), n - 2);
  // np.interp searches by value; guard the rounding of the floor above.
  let i = k;
  if (p.t[i] > x) i--;
  else if (p.t[i + 1] <= x && i < n - 2) i++;
  const slope = (p.thrust[i + 1] - p.thrust[i]) / (p.t[i + 1] - p.t[i]);
  return slope * (x - p.t[i]) + p.thrust[i];
}

export interface Comparison {
  t: number[];
  measured: number[];
  predicted: number[];
  shift: number;
  lag: number;
  impulseRatio: number;
  peakRatio: number;
  burnTimeRatio: number;
  averageRatio: number;
  nrmse: number;
  prediction: Prediction;
}

export function compare(c: Capture, rep: BurnReport, pred: Prediction): Comparison {
  const lo = rep.tStart - 0.25;
  const hi = rep.tEnd + 0.5;
  const t: number[] = [];
  const meas: number[] = [];
  for (let i = 0; i < c.t.length; i++) {
    if (c.t[i] >= lo && c.t[i] <= hi) {
      t.push(c.t[i]);
      meas.push(c.thrust[i] - rep.baseline);
    }
  }
  const inside: number[] = [];
  t.forEach((x, i) => x >= rep.tStart && x <= rep.tEnd && inside.push(i));
  if (inside.length < 3) throw new Error('Too few samples inside the burn window to compare with the model.');
  const base = rep.tStart - pred.tStart;
  const steps = Math.round(SEARCH_S / STEP_S);
  let bestK = 0;
  let bestSse = Infinity;
  for (let k = -steps; k <= steps; k++) {
    const s = base + k * STEP_S;
    let sse = 0;
    for (const i of inside) {
      const d = meas[i] - modelAt(pred, t[i] - s);
      sse += d * d;
    }
    if (sse < bestSse - 1e-12) {
      bestK = k;
      bestSse = sse;
    }
  }
  const shift = base + bestK * STEP_S;
  return {
    t,
    measured: meas,
    predicted: t.map((x) => modelAt(pred, x - shift)),
    shift,
    lag: bestK * STEP_S,
    impulseRatio: rep.totalImpulse / pred.totalImpulse,
    peakRatio: rep.peakThrust / pred.peakThrust,
    burnTimeRatio: rep.burnTime / pred.burnTime,
    averageRatio: rep.averageThrust / pred.averageThrust,
    nrmse: Math.sqrt(bestSse / inside.length) / pred.averageThrust,
    prediction: pred,
  };
}

// ------------------------------------------------------------------ RASP .eng

/** Ramer-Douglas-Peucker on a curve scaled to unit time and thrust; kept indices. */
export function simplify(t: ArrayLike<number>, f: ArrayLike<number>, eps: number): number[] {
  const n = t.length;
  const keep = new Uint8Array(n);
  keep[0] = keep[n - 1] = 1;
  const stack: [number, number][] = [[0, n - 1]];
  while (stack.length) {
    const [a, b] = stack.pop()!;
    if (b - a < 2) continue;
    const dt = t[b] - t[a];
    const df = f[b] - f[a];
    const norm = Math.hypot(dt, df) || 1;
    let bi = -1;
    let bd = -1;
    for (let i = a + 1; i < b; i++) {
      const d = Math.abs(df * (t[i] - t[a]) - dt * (f[i] - f[a])) / norm;
      if (d > bd) {
        bi = i;
        bd = d;
      }
    }
    if (bd > eps) {
      keep[bi] = 1;
      stack.push([a, bi], [bi, b]);
    }
  }
  const out: number[] = [];
  keep.forEach((k, i) => k && out.push(i));
  return out;
}

/** Smallest RDP tolerance (bisection) that leaves at most maxPoints points. */
export function thin(t: ArrayLike<number>, f: ArrayLike<number>, maxPoints: number): number[] {
  const n = t.length;
  if (n <= maxPoints) return Array.from({ length: n }, (_, i) => i);
  if (maxPoints < 3) throw new Error('a thrust curve needs at least 3 points');
  const spanT = t[n - 1] - t[0] || 1;
  let spanF = 0;
  for (let i = 0; i < n; i++) spanF = Math.max(spanF, Math.abs(f[i]));
  spanF ||= 1;
  const ts = Array.from(t, (x) => (x - t[0]) / spanT);
  const fs = Array.from(f, (y) => y / spanF);
  let lo = 0;
  let hi = 1;
  let best = simplify(ts, fs, hi);
  for (let k = 0; k < 40; k++) {
    const mid = 0.5 * (lo + hi);
    const idx = simplify(ts, fs, mid);
    if (idx.length <= maxPoints) {
      hi = mid;
      best = idx;
    } else lo = mid;
  }
  return best;
}

export interface EngMotor {
  name: string;
  diameterMm: number;
  lengthMm: number;
  delays: string;
  propellantKg: number;
  totalKg: number;
  manufacturer: string;
  t: number[];
  thrust: number[];
  comments: string[];
  /** points in the window before thinning */
  sourcePoints: number;
}

export interface CaseInfo {
  odMm: number;
  lengthMm: number;
  hardwareKg: number;
}

export function engFromCapture(c: Capture, rep: BurnReport, opts: { caseInfo?: CaseInfo | null; propellantKg?: number | null; name?: string; maxPoints?: number } = {}): EngMotor {
  const t: number[] = [];
  const f: number[] = [];
  for (let i = 0; i < c.t.length; i++) {
    if (c.t[i] > rep.tStart && c.t[i] < rep.tEnd) {
      t.push(c.t[i] - rep.tStart);
      f.push(Math.max(c.thrust[i] - rep.baseline, 0));
    }
  }
  t.push(rep.burnTime);
  f.push(0);
  const keep = thin(t, f, opts.maxPoints ?? MAX_POINTS);
  const ci = opts.caseInfo ?? null;
  const prop = opts.propellantKg ?? 0;
  const comments = [
    `${rep.designation} static fire reduced by hotfire (NFPA 1125, 5 % of peak window)`,
    `source: ${c.name}`,
    `total impulse ${rep.totalImpulse.toFixed(1)} Ns, average ${rep.averageThrust.toFixed(1)} N, peak ${rep.peakThrust.toFixed(1)} N, burn ${rep.burnTime.toFixed(3)} s`,
    `${keep.length} of ${t.length} points kept (Ramer-Douglas-Peucker)`,
  ];
  if (!ci) comments.push('case size unknown: diameter and length are 0, edit before use');
  return {
    name: opts.name || `Hotfire-${rep.designation}`,
    diameterMm: ci?.odMm ?? 0,
    lengthMm: ci?.lengthMm ?? 0,
    delays: 'P',
    propellantKg: prop,
    totalKg: prop + (ci?.hardwareKg ?? 0),
    manufacturer: 'Hotfire',
    t: keep.map((i) => t[i]),
    thrust: keep.map((i) => f[i]),
    comments,
    sourcePoints: t.length,
  };
}

const mm = (x: number): string => (Math.abs(x - Math.round(x)) < 1e-6 ? x.toFixed(0) : x.toFixed(1));

export function engText(m: EngMotor): string {
  const lines = m.comments.map((c) => (c ? `; ${c}` : ';'));
  lines.push(`${m.name} ${mm(m.diameterMm)} ${mm(m.lengthMm)} ${m.delays} ${m.propellantKg.toFixed(4)} ${m.totalKg.toFixed(4)} ${m.manufacturer}`);
  m.t.forEach((t, i) => lines.push(`   ${t.toFixed(4)} ${m.thrust[i].toFixed(2)}`));
  return lines.join('\n') + '\n';
}

/** Impulse of an .eng curve including its implicit (0, 0) start, N·s. */
export function engImpulse(m: EngMotor): number {
  let I = 0;
  let pt = 0;
  let pf = 0;
  m.t.forEach((t, i) => {
    I += 0.5 * (pf + m.thrust[i]) * (t - pt);
    pt = t;
    pf = m.thrust[i];
  });
  return I;
}

export interface FullReport {
  capture: Capture;
  burn: BurnReport;
  comparison: Comparison | null;
  eng: EngMotor;
}

/** Everything the report sheet shows, from one capture. Throws with a readable message. */
export function buildReport(c: Capture, model: { pred: Prediction; propellantKg: number; caseInfo: CaseInfo } | null): FullReport {
  const burn = analyze({ t: c.t, thrust: c.thrust, temp: c.temp, fireTime: c.fireTime }, model?.propellantKg ?? null);
  let comparison: Comparison | null = null;
  if (model) {
    try {
      comparison = compare(c, burn, model.pred);
    } catch {
      comparison = null;
    }
  }
  const eng = engFromCapture(c, burn, { caseInfo: model?.caseInfo, propellantKg: model?.propellantKg });
  return { capture: c, burn, comparison, eng };
}

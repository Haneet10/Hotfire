// Burn reduction, browser port of hotfire/analysis.py (NFPA 1125 / NAR conventions):
// burn time between the 5 %-of-peak crossings, trapezoidal impulse with interpolated
// end points, baseline from the quiet pre-fire window. test/analysis.test.ts checks
// it against the Python report for the same capture.

export const THRESHOLD = 0.05;
const LETTERS = 'ABCDEFGHIJKLMNO';

export interface MotorClass {
  letter: string;
  lower: number;
  upper: number;
  fraction: number;
}

export interface BurnReport {
  totalImpulse: number;
  burnTime: number;
  averageThrust: number;
  peakThrust: number;
  /** s from burn start to peak thrust */
  timeToPeak: number;
  tStart: number;
  tEnd: number;
  baseline: number;
  noiseRms: number;
  motorClass: MotorClass;
  designation: string;
  ignitionDelay: number | null;
  peakTemp: number | null;
  specificImpulse: number | null;
}

export function impulseClass(I: number): MotorClass {
  if (!(I > 0)) throw new Error('total impulse must be positive');
  if (I <= 0.625) return { letter: '1/4A', lower: 0, upper: 0.625, fraction: I / 0.625 };
  if (I <= 1.25) return { letter: '1/2A', lower: 0.625, upper: 1.25, fraction: (I - 0.625) / 0.625 };
  const n = Math.max(0, Math.ceil(Math.log2(I / 2.5) - 1e-12));
  if (n >= LETTERS.length) throw new Error(`${I.toFixed(0)} N·s is beyond the O class`);
  const upper = 2.5 * 2 ** n;
  const lower = upper / 2;
  return { letter: LETTERS[n], lower, upper, fraction: (I - lower) / (upper - lower) };
}

const lerp = (t0: number, f0: number, t1: number, f1: number, level: number): number =>
  f1 === f0 ? t0 : t0 + ((level - f0) * (t1 - t0)) / (f1 - f0);

export function interpAt(t: ArrayLike<number>, f: ArrayLike<number>, x: number): number {
  let lo = 0;
  let hi = t.length - 1;
  if (x <= t[0]) return f[0];
  if (x >= t[hi]) return f[hi];
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (t[mid] <= x) lo = mid;
    else hi = mid;
  }
  return f[lo] + ((f[hi] - f[lo]) * (x - t[lo])) / (t[hi] - t[lo]);
}

const median = (xs: number[]): number => {
  const s = [...xs].sort((a, b) => a - b);
  const m = s.length >> 1;
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
};

/** Burn window between the threshold crossings around the peak (hotfire.analysis.burn_window). */
export function burnWindow(t: ArrayLike<number>, f: ArrayLike<number>, threshold = THRESHOLD, peakIndex?: number): { tStart: number; tEnd: number } {
  const n = t.length;
  let peakI = peakIndex ?? 0;
  if (peakIndex === undefined) for (let k = 1; k < n; k++) if (f[k] > f[peakI]) peakI = k;
  const level = threshold * f[peakI];
  let i = peakI;
  while (i > 0 && f[i - 1] >= level) i--;
  let j = peakI;
  while (j < n - 1 && f[j + 1] >= level) j++;
  const tStart = i > 0 ? lerp(t[i - 1], f[i - 1], t[i], f[i], level) : t[0];
  const tEnd = j < n - 1 ? lerp(t[j], f[j], t[j + 1], f[j + 1], level) : t[n - 1];
  return { tStart, tEnd };
}

/** Trapezoid over [tStart, tEnd] with interpolated end points (hotfire.analysis.integrate_window). */
export function integrateWindow(t: ArrayLike<number>, f: ArrayLike<number>, tStart: number, tEnd: number): number {
  let impulse = 0;
  let pt = tStart;
  let pf = interpAt(t, f, tStart);
  for (let k = 0; k < t.length; k++) {
    if (t[k] <= tStart || t[k] >= tEnd) continue;
    impulse += 0.5 * (pf + f[k]) * (t[k] - pt);
    pt = t[k];
    pf = f[k];
  }
  return impulse + 0.5 * (pf + interpAt(t, f, tEnd)) * (tEnd - pt);
}

export interface Series {
  t: ArrayLike<number>;
  thrust: ArrayLike<number>;
  temp?: ArrayLike<number>;
  fireTime: number | null;
}

/** Reduce a static fire. Throws when no burn stands out of the noise. */
export function analyze(s: Series, propellantMassKg: number | null = null, threshold = THRESHOLD): BurnReport {
  const { t, thrust, fireTime } = s;
  const n = t.length;
  if (n < 8) throw new Error('record is too short to analyse');
  const quietIdx: number[] = [];
  const cut = fireTime ?? t[0] + 0.1 * (t[n - 1] - t[0]);
  for (let i = 0; i < n; i++) if (t[i] < cut) quietIdx.push(i);
  if (quietIdx.length < 4) {
    quietIdx.length = 0;
    for (let i = 0; i < Math.max(4, n / 20); i++) quietIdx.push(i);
  }
  const q = quietIdx.map((i) => thrust[i]);
  const baseline = median(q);
  const mean = q.reduce((a, b) => a + b, 0) / q.length;
  const noise = Math.sqrt(q.reduce((a, b) => a + (b - mean) ** 2, 0) / q.length);
  const f = Float64Array.from(thrust, (x) => x - baseline);
  let peakI = 0;
  for (let i = 1; i < n; i++) if (f[i] > f[peakI]) peakI = i;
  const peak = f[peakI];
  if (peak < Math.max(10 * noise, 1e-9)) throw new Error(`no burn found: peak ${peak.toFixed(2)} N is within the noise floor`);
  const { tStart, tEnd } = burnWindow(t, f, threshold, peakI);
  const impulse = integrateWindow(t, f, tStart, tEnd);
  const burnTime = tEnd - tStart;
  let peakTemp: number | null = null;
  if (s.temp) for (const x of Array.from(s.temp)) if (Number.isFinite(x)) peakTemp = peakTemp === null ? x : Math.max(peakTemp, x);
  const cls = impulseClass(impulse);
  const avg = impulse / burnTime;
  return {
    totalImpulse: impulse,
    burnTime,
    averageThrust: avg,
    peakThrust: peak,
    timeToPeak: t[peakI] - tStart,
    tStart,
    tEnd,
    baseline,
    noiseRms: noise,
    motorClass: cls,
    designation: `${cls.letter}${Math.round(avg)}`,
    ignitionDelay: fireTime !== null ? tStart - fireTime : null,
    peakTemp,
    specificImpulse: propellantMassKg ? impulse / (propellantMassKg * 9.80665) : null,
  };
}

/**
 * Load-cell sizing for the HX711: how many ADC counts a newton is worth, how much
 * of the converter's input range the motor uses, and the noise floor in newtons.
 *
 * HX711 (Avia Semiconductor data sheet, rev 2.0):
 *   - channel A differential full scale is ±0.5 AVDD / gain, read as 24-bit two's
 *     complement, so 2^23 counts span 0.5 AVDD / gain;
 *   - input-referred noise at gain 128 is 50 nV rms at 10 SPS and 90 nV rms at 80 SPS.
 * The bridge is excited from AVDD (E+ to the module's regulated AVDD), so the
 * measurement is ratiometric: counts per newton do not depend on AVDD at all,
 *
 *   counts/N = 2^24 · gain · S / F_cap,        S = rated output in V/V,
 *
 * but the noise floor does, because the noise is a fixed voltage at the input.
 */

export const G0 = 9.80665;
export const FULL_SCALE_COUNTS = 2 ** 23;

export interface CellSpec {
  /** Rated capacity, kg. */
  capacityKg: number;
  /** Rated output, mV/V. */
  ratedMvPerV: number;
  /** HX711 channel A gain (128 or 64). */
  gain?: number;
  /** Excitation = the module's AVDD, V. */
  excitationV?: number;
  /** 10 or 80 samples per second. */
  sps?: 10 | 80;
}

export interface Sizing {
  capacityN: number;
  countsPerNewton: number;
  /** Bridge output at full capacity, mV. */
  fullScaleMv: number;
  /** Fraction of the HX711 range the cell's own full capacity uses. */
  capacityRange: number;
  /** Fraction of the HX711 range the expected peak uses. */
  peakRange: number;
  noiseCounts: number;
  noiseN: number;
  /** Capacity / expected peak. */
  margin: number;
  /** Peak / noise, as a ratio. */
  dynamicRange: number;
  verdict: 'ok' | 'oversized' | 'undersized' | 'tight';
  message: string;
}

export function sizeCell(spec: CellSpec, peakN: number): Sizing {
  const gain = spec.gain ?? 128;
  const avdd = spec.excitationV ?? 4.3;
  const sps = spec.sps ?? 80;
  if (!(spec.capacityKg > 0) || !(spec.ratedMvPerV > 0) || !(peakN > 0)) throw new RangeError('capacity, rated output and peak thrust must be positive');
  const s = spec.ratedMvPerV / 1000;
  const capacityN = spec.capacityKg * G0;
  const countsPerNewton = (2 ** 24 * gain * s) / capacityN;
  const countsPerVolt = (2 ** 24 * gain) / avdd;
  const noiseV = sps === 80 ? 90e-9 : 50e-9;
  const noiseCounts = noiseV * countsPerVolt;
  const noiseN = noiseCounts / countsPerNewton;
  const capacityRange = (capacityN * countsPerNewton) / FULL_SCALE_COUNTS;
  const peakRange = (peakN * countsPerNewton) / FULL_SCALE_COUNTS;
  const margin = capacityN / peakN;
  const dynamicRange = peakN / noiseN;

  let verdict: Sizing['verdict'];
  let message: string;
  if (capacityRange > 1) {
    verdict = 'undersized';
    message = `The cell's own output overranges the HX711 at gain ${gain}. Use gain 64 or a lower mV/V cell.`;
  } else if (margin < 1.5) {
    verdict = 'undersized';
    message = 'Less than 1.5× the expected peak. A pressure spike or a hard start could overload the cell; go one size up.';
  } else if (margin < 2) {
    verdict = 'tight';
    message = 'Works, but with little margin for a pressure spike. Two times the peak or more is the usual rule.';
  } else if (dynamicRange < 1000) {
    verdict = 'oversized';
    message = 'Safe, but the peak is less than 1000× the noise floor, so the tail-off and ignition will be hard to resolve. A smaller cell reads finer.';
  } else {
    verdict = 'ok';
    message = `Good match: ${margin.toFixed(1)}× margin over the peak and a noise floor of ${fmtN(noiseN)}.`;
  }
  return { capacityN, countsPerNewton, fullScaleMv: s * avdd * 1000, capacityRange, peakRange, noiseCounts, noiseN, margin, dynamicRange, verdict, message };
}

export function fmtN(n: number): string {
  if (n < 0.01) return `${(n * 1000).toFixed(1)} mN`;
  if (n < 1) return `${(n * 1000).toFixed(0)} mN`;
  return `${n.toFixed(1)} N`;
}

/** Standard S-beam capacities, kg. */
export const CAPACITIES = [5, 10, 20, 50, 100, 200, 300, 500] as const;
export const RATED_OUTPUTS = [1, 1.5, 2, 3] as const;

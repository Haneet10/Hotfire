/**
 * The Validation view: the evidence that the stand measures correctly and that the
 * ballistics model predicts real motors. All numbers come from `hotfire.validation`
 * (exported to public/validation.json by `python -m hotfire.webdata`); the browser
 * re-reduces each measured trace with its own analysis as a cross-check.
 */
import { analyze, impulseClass, type BurnReport } from './analysis';
import { niceCeil } from './chart';
import { trackRail } from './rail';

export interface CertifiedEntry {
  maker: string;
  product: string;
  designation: string;
  label_impulse: number | null;
  label_average: number;
  file: string;
  diameter_mm: number;
  propellant_kg: number;
  cell_kg: number;
  counts_per_newton: number | null;
  curve: { t: number[]; f: number[] };
  reference: { total_impulse: number; average_thrust: number; burn_time: number; peak_thrust: number; t_start: number };
  measured: { fire_time: number; t: number[]; f: number[] };
  reduction: { designation: string; total_impulse: number; average_thrust: number; burn_time: number; peak_thrust: number; t_start: number; noise_rms: number };
  errors: { impulse: number; label_impulse: number | null; average_label: number; average_reference: number; burn_time: number };
  class_edge: boolean;
  passed: boolean;
}

export interface FireStats {
  average_thrust: number;
  burn_time: number;
  isp: number;
  peak_pressure: number | null;
}

export interface StaticFireEntry {
  key: string;
  title: string;
  throat_mm: number;
  calibration: boolean;
  measured: FireStats;
  openmotor: FireStats;
  model: FireStats;
  curve: { dt: number; thrust: number[]; pressure: number[] };
}

export interface ValidationData {
  certified: CertifiedEntry[];
  static_fires: { c_star_efficiency: number; fires: StaticFireEntry[] };
}

/** The browser's own reduction of an exported trace (the same code the Report view runs). */
export function reduceInBrowser(e: CertifiedEntry): BurnReport {
  return analyze({ t: e.measured.t, thrust: e.measured.f, fireTime: e.measured.fire_time }, e.propellant_kg || null);
}

// ------------------------------------------------------------------ helpers

const SVG = 'http://www.w3.org/2000/svg';
const $ = <T extends HTMLElement = HTMLElement>(id: string) => document.getElementById(id) as T;
const esc = (s: string): string => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const reduced = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;

/** Signed percentage with a real minus sign, e.g. "−0.13 %". */
export function pct(x: number | null, digits = 2): string {
  if (x === null) return '—';
  const v = 100 * x;
  if (Math.abs(v) < 0.5 * 10 ** -digits) return `0.${'0'.repeat(digits)}\u00a0%`;
  return `${v >= 0 ? '+' : '−'}${Math.abs(v).toFixed(digits)}\u00a0%`;
}
const grp = (x: number, d = 0): string => x.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d }).replace(/,/g, ' ');

function el<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number>, parent?: Element): SVGElementTagNameMap[K] {
  const e = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  parent?.appendChild(e);
  return e;
}
function label(parent: Element, x: number, y: number, s: string, cls: string, anchor = 'start'): SVGTextElement {
  const t = el('text', { x, y, class: cls, 'text-anchor': anchor }, parent);
  t.textContent = s;
  return t;
}
function line(xs: number[], ys: number[]): string {
  let d = '';
  for (let i = 0; i < xs.length; i++) d += `${i ? 'L' : 'M'}${xs[i].toFixed(1)} ${ys[i].toFixed(1)}`;
  return d;
}
function niceStep(span: number, target: number): number {
  const raw = span / target;
  const p = 10 ** Math.floor(Math.log10(raw));
  const m = raw / p;
  return (m < 1.5 ? 1 : m < 3.5 ? 2 : m < 7.5 ? 5 : 10) * p;
}

interface Frame {
  W: number;
  H: number;
  l: number;
  r: number;
  t: number;
  b: number;
  x0: number;
  x1: number;
  y0: number;
  y1: number;
}
const sx = (f: Frame, x: number) => f.l + ((x - f.x0) / (f.x1 - f.x0)) * (f.W - f.l - f.r);
const sy = (f: Frame, y: number) => f.H - f.b - ((y - f.y0) / (f.y1 - f.y0)) * (f.H - f.t - f.b);

function axes(svg: SVGSVGElement, f: Frame, yStep: number, xStep: number, yUnit: string, xUnit: string, yScale = 1): void {
  const g = el('g', { class: 'va-ax' }, svg);
  for (let y = Math.ceil(f.y0 / yStep) * yStep; y <= f.y1 + 1e-9; y += yStep) {
    const Y = sy(f, y);
    el('line', { x1: f.l, x2: f.W - f.r, y1: Y, y2: Y, class: Math.abs(y) < 1e-9 ? 'va-zero' : 'va-grid' }, g);
    label(g, f.l - 8, Y + 3.5, `${+(y / yScale).toFixed(6)}`, 'va-num', 'end');
  }
  label(g, f.l - 8, f.t - 8, yUnit, 'va-unit', 'end');
  for (let x = Math.ceil(f.x0 / xStep) * xStep; x <= f.x1 + 1e-9; x += xStep) {
    const X = sx(f, x);
    el('line', { x1: X, x2: X, y1: f.H - f.b, y2: f.H - f.b + 4, class: 'va-tick' }, g);
    label(g, X, f.H - f.b + 17, `${+x.toFixed(3)}`, 'va-num', 'middle');
  }
  label(g, f.W - f.r, f.H - f.b + 31, xUnit, 'va-unit', 'end');
}

// ------------------------------------------------------------------ certified motors

/** Published curve (time from its own 5 % rise) and the stand's trace on the same clock. */
function certifiedSeries(e: CertifiedEntry): { cx: number[]; cy: number[]; mx: number[]; my: number[] } {
  const cx = [0, ...e.curve.t].map((t) => t - e.reference.t_start);
  const cy = [0, ...e.curve.f];
  const base = e.measured.f.slice(0, Math.max(4, e.measured.t.findIndex((t) => t >= e.measured.fire_time)));
  const sorted = [...base].sort((a, b) => a - b);
  const b0 = sorted[Math.floor(sorted.length / 2)] ?? 0;
  const mx = e.measured.t.map((t) => t - e.reduction.t_start);
  const my = e.measured.f.map((f) => Math.max(0, f - b0));
  return { cx, cy, mx, my };
}

function focusFigure(host: HTMLElement, e: CertifiedEntry): void {
  const W = Math.max(300, host.clientWidth || 640);
  const compact = W < 560;
  const H = compact ? 236 : 320;
  const { cx, cy, mx, my } = certifiedSeries(e);
  const span = e.reduction.burn_time;
  const pad = Math.max(0.15, span * 0.08);
  const fr: Frame = { W, H, l: 50, r: 12, t: 26, b: 42, x0: -pad, x1: span + pad * 1.5, y0: 0, y1: niceCeil(Math.max(...cy, ...my) * 1.1) };
  const svg = el('svg', {
    width: W,
    height: H,
    viewBox: `0 0 ${W} ${H}`,
    role: 'img',
    'aria-label': `${e.maker} ${e.designation}: published thrust curve and the stand's measurement. Measured ${grp(e.reduction.total_impulse, 1)} newton-seconds, ${pct(e.errors.impulse)} against the curve.`,
  });
  el('rect', { x: sx(fr, 0), y: fr.t, width: sx(fr, span) - sx(fr, 0), height: H - fr.t - fr.b, class: 'va-window' }, svg);
  axes(svg, fr, niceStep(fr.y1, compact ? 4 : 5), niceStep(fr.x1 - fr.x0, compact ? 4 : 8), 'N', 's from burn start');
  const g = el('g', { class: 'va-data' }, svg);
  const xs: number[] = [];
  const ys: number[] = [];
  mx.forEach((x, i) => {
    if (x < fr.x0 || x > fr.x1) return;
    xs.push(sx(fr, x));
    ys.push(sy(fr, my[i]));
  });
  el('path', { d: line(cx.map((x) => sx(fr, x)), cy.map((y) => sy(fr, y))), class: 'va-cert' }, g);
  el('path', { d: line(xs, ys), class: 'va-meas' }, g);
  // The published points, drawn like a data sheet's plotted values.
  cx.forEach((x, i) => {
    if (i === 0) return;
    const X = sx(fr, x);
    const Y = sy(fr, cy[i]);
    el('rect', { x: X - 2.5, y: Y - 2.5, width: 5, height: 5, class: 'va-pt' }, g);
  });
  const ya = sy(fr, e.reduction.average_thrust);
  el('line', { x1: sx(fr, 0), x2: sx(fr, span), y1: ya, y2: ya, class: 'va-avg' }, g);
  const tag = label(g, sx(fr, span * 0.5), ya + 15, `avg ${grp(e.reduction.average_thrust, 1)} N`, 'va-tag', 'middle');
  tag.setAttribute('paint-order', 'stroke');
  const X1 = sx(fr, span);
  el('line', { x1: X1, x2: X1, y1: fr.t, y2: H - fr.b, class: 'va-edge' }, g);
  label(g, X1 - 4, fr.t + 12, `${span.toFixed(2)} s`, 'va-tag', 'end');
  host.replaceChildren(svg);
}

function spark(e: CertifiedEntry): string {
  const W = 112;
  const H = 30;
  const { cx, cy, mx, my } = certifiedSeries(e);
  const x1 = e.reduction.burn_time * 1.08;
  const x0 = -0.05 * x1;
  const y1 = Math.max(...cy, ...my) * 1.05;
  const X = (x: number) => ((x - x0) / (x1 - x0)) * W;
  const Y = (y: number) => H - 1 - (y / y1) * (H - 3);
  const keep = mx.map((x, i) => [x, my[i]] as const).filter(([x]) => x >= x0 && x <= x1);
  return `<svg class="va-spark" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true">
    <path class="va-cert" d="${line(cx.map(X), cy.map(Y))}"/>
    <path class="va-meas" d="${line(keep.map((p) => X(p[0])), keep.map((p) => Y(p[1])))}"/></svg>`;
}

function readouts(e: CertifiedEntry, browser: BurnReport | null): string {
  const r = e.reduction;
  const li = e.label_impulse;
  const certified = li ?? e.reference.total_impulse;
  const mc = impulseClass(certified);
  const edge = e.class_edge
    ? `<p class="va-callout"><b>Class edge.</b> The ${mc.letter} class starts at ${grp(mc.lower)}&nbsp;N·s and this motor is certified at ${grp(certified)}&nbsp;N·s, ${(100 * (certified / mc.lower - 1)).toFixed(2)}&nbsp;% above it. The stand reads ${pct(e.errors.label_impulse ?? e.errors.impulse)}, well inside the tolerance, which is enough to call it ${esc(r.designation)}. A real certification would report the same number and flag the edge.</p>`
    : '';
  const browserNote = browser
    ? `<div><dt>This browser</dt><dd>${grp(browser.totalImpulse, 1)}<small>N·s, ${Math.abs(browser.totalImpulse / r.total_impulse - 1) < 1e-4 ? 'same as Python' : pct(browser.totalImpulse / r.total_impulse - 1, 3)}</small></dd></div>`
    : '';
  return `
    <div class="va-pair">
      <div class="va-side">
        <span class="va-kick">Certified</span>
        <span class="va-desig">${esc(e.designation)}</span>
        <span class="va-sub">${li !== null ? `${grp(li)} N·s on the label` : `${grp(e.reference.total_impulse, 1)} N·s from the curve`}</span>
      </div>
      <div class="va-side hot">
        <span class="va-kick">Hotfire measured</span>
        <span class="va-desig">${esc(r.designation)}</span>
        <span class="va-sub">${grp(r.total_impulse, 1)} N·s, ${pct(e.errors.label_impulse ?? e.errors.impulse)}</span>
      </div>
    </div>
    <dl class="va-facts">
      <div><dt>Impulse vs curve</dt><dd>${pct(e.errors.impulse)}</dd></div>
      <div><dt>Average vs label</dt><dd>${pct(e.errors.average_label, 1)}<small>${grp(r.average_thrust, 1)} N</small></dd></div>
      <div><dt>Burn time</dt><dd>${r.burn_time.toFixed(2)}<small>s, ${pct(e.errors.burn_time, 1)}</small></dd></div>
      <div><dt>Load cell</dt><dd>${e.cell_kg}<small>kg S-beam${e.counts_per_newton ? `, ${grp(e.counts_per_newton)} counts/N` : ''}</small></dd></div>
      <div><dt>Noise floor</dt><dd>${(r.noise_rms * 1000).toFixed(0)}<small>mN rms</small></dd></div>
      ${browserNote}
    </dl>
    ${edge}`;
}

// ------------------------------------------------------------------ static fires

function fireFigure(host: HTMLElement, fires: StaticFireEntry[]): void {
  const W = Math.max(300, host.clientWidth || 640);
  const compact = W < 560;
  const H = compact ? 240 : 300;
  const tMax = Math.max(...fires.map((f) => Math.max(f.curve.thrust.length * f.curve.dt, f.measured.burn_time)));
  const fMax = Math.max(...fires.map((f) => Math.max(...f.curve.thrust, f.measured.average_thrust)));
  const fr: Frame = { W, H, l: 44, r: 12, t: 26, b: 42, x0: 0, x1: Math.ceil(tMax), y0: 0, y1: niceCeil(fMax * 1.08) };
  const svg = el('svg', {
    width: W,
    height: H,
    viewBox: `0 0 ${W} ${H}`,
    role: 'img',
    'aria-label': 'Predicted thrust of both MIT static fires, with each measured average thrust and burn time drawn as a dashed box of equal impulse.',
  });
  axes(svg, fr, niceStep(fr.y1, compact ? 4 : 5), niceStep(fr.x1, compact ? 5 : 10), 'kN', 's from ignition', 1000);
  fires.forEach((f) => {
    const cls = f.calibration ? 'fitted' : 'pred';
    // The measured firing as average thrust x burn time, starting at the model's own 5 % rise.
    let t0 = 0;
    const peak = Math.max(...f.curve.thrust);
    const i0 = f.curve.thrust.findIndex((x) => x >= 0.05 * peak);
    if (i0 > 0) t0 = i0 * f.curve.dt;
    const bx = sx(fr, t0);
    const by = sy(fr, f.measured.average_thrust);
    el('rect', { x: bx, y: by, width: sx(fr, t0 + f.measured.burn_time) - bx, height: sy(fr, 0) - by, class: `va-box ${cls}` }, svg);
    const xs = f.curve.thrust.map((_, i) => sx(fr, i * f.curve.dt));
    const ys = f.curve.thrust.map((y) => sy(fr, y));
    el('path', { d: line(xs, ys), class: `va-model ${cls}` }, svg);
  });
  host.replaceChildren(svg);
}

function fireTable(fires: StaticFireEntry[]): string {
  const rows: [string, keyof FireStats, number, string][] = [
    ['Average thrust', 'average_thrust', 0, 'N'],
    ['Burn time', 'burn_time', 2, 's'],
    ['Specific impulse', 'isp', 1, 's'],
    ['Peak chamber pressure', 'peak_pressure', 2, 'MPa'],
  ];
  const cell = (v: number | null, d: number, extra = '') => (v === null ? `<td class="num muted${extra}">—</td>` : `<td class="num${extra}">${grp(v, d)}</td>`);
  const err = (m: number | null, x: number | null, own: boolean) => {
    const extra = own ? ' va-err' : ' muted wide';
    if (m === null || x === null) return `<td class="num${extra}">—</td>`;
    const e = x / m - 1;
    return `<td class="num${extra}${own && Math.abs(e) >= 0.1 ? ' far' : ''}">${pct(e, 1)}</td>`;
  };
  return fires
    .map(
      (f) => `
    <div class="table-scroll va-fire">
      <table class="hw-table va-ftable">
        <caption><span class="va-cap-k ${f.calibration ? 'fitted' : 'pred'}">${f.calibration ? 'Fitted' : 'Predicted'}</span>${esc(f.title)}</caption>
        <thead><tr><th scope="col">Quantity</th><th scope="col" class="num">Measured</th><th scope="col" class="num">Hotfire</th><th scope="col" class="num">Error</th><th scope="col" class="num wide">openMotor</th><th scope="col" class="num wide">Error</th></tr></thead>
        <tbody>${rows
          .map(
            ([name, key, d, unit]) =>
              `<tr><th scope="row">${name} <span class="muted">${unit}</span></th>${cell(f.measured[key], d)}${cell(f.model[key], d)}${err(f.measured[key], f.model[key], true)}${cell(f.openmotor[key], d, ' wide')}${err(f.measured[key], f.openmotor[key], false)}</tr>`,
          )
          .join('')}</tbody>
      </table>
    </div>`,
    )
    .join('');
}

// ------------------------------------------------------------------ view

let data: ValidationData | null = null;
let selected = 0;
let started = false;

function selectMotor(i: number, focus = false): void {
  if (!data) return;
  selected = i;
  const e = data.certified[i];
  document.querySelectorAll<HTMLButtonElement>('#va-ledger button[data-i]').forEach((b) => {
    const on = Number(b.dataset.i) === i;
    b.setAttribute('aria-pressed', String(on));
    b.closest('tr')!.classList.toggle('lit', on);
  });
  const fig = $('va-focus');
  const swap = () => {
    $('va-focus-title').textContent = `${e.maker} ${e.product}`;
    $('va-focus-meta').textContent = `${e.diameter_mm} mm · ${e.file}`;
    focusFigure(fig, e);
    let browser: BurnReport | null = null;
    try {
      browser = reduceInBrowser(e);
    } catch {
      browser = null;
    }
    $('va-readouts').innerHTML = readouts(e, browser);
    fig.classList.remove('fading');
  };
  if (reduced || !fig.firstChild) swap();
  else {
    fig.classList.add('fading');
    window.setTimeout(swap, 140);
  }
  if (focus) document.querySelector<HTMLButtonElement>(`#va-ledger button[data-i="${i}"]`)?.focus();
}

function ledger(d: ValidationData): void {
  const body = $('va-ledger').querySelector('tbody')!;
  body.innerHTML = d.certified
    .map(
      (e, i) => `<tr>
      <th scope="row"><button type="button" class="va-pick" data-i="${i}" aria-pressed="false"><span class="va-maker">${esc(e.maker === 'Animal Motor Works' ? 'AMW' : e.maker)}</span><span class="va-name">${esc(e.designation)}</span></button></th>
      <td class="wide">${spark(e)}</td>
      <td class="num wide">${e.cell_kg} kg</td>
      <td class="num narrow-hide">${e.label_impulse !== null ? grp(e.label_impulse) : `<span class="muted">${grp(e.reference.total_impulse)}</span>`}</td>
      <td class="num">${grp(e.reduction.total_impulse, 1)}</td>
      <td class="num va-err">${pct(e.errors.label_impulse ?? e.errors.impulse)}</td>
      <td class="num mono">${esc(e.reduction.designation)}</td>
      <td class="va-res ${e.passed ? 'ok' : 'bad'}">${e.passed ? '<svg viewBox="0 0 14 14" aria-hidden="true"><path d="M2.5 7.5l3 3 6-7"/></svg><span class="va-res-word">pass</span>' : 'fail'}</td>
    </tr>`,
    )
    .join('');
  body.querySelectorAll<HTMLButtonElement>('button[data-i]').forEach((b) => {
    b.addEventListener('click', () => selectMotor(Number(b.dataset.i)));
    b.addEventListener('keydown', (ev) => {
      const n = d.certified.length;
      const i = Number(b.dataset.i);
      if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
        ev.preventDefault();
        selectMotor((i + (ev.key === 'ArrowDown' ? 1 : n - 1)) % n, true);
      }
    });
  });
}

function summary(d: ValidationData): void {
  const worst = d.certified.reduce((w, e) => (Math.abs(e.errors.impulse) > Math.abs(w) ? e.errors.impulse : w), 0);
  const pred = d.static_fires.fires.find((f) => !f.calibration);
  $('va-n').textContent = String(d.certified.length);
  $('va-worst').textContent = Math.abs(100 * worst).toFixed(2);
  if (pred) $('va-pred').textContent = (100 * Math.abs(pred.model.average_thrust / pred.measured.average_thrust - 1)).toFixed(0);
  $('va-pass').textContent = `${d.certified.filter((e) => e.passed).length} of ${d.certified.length} within tolerance`;
  $('va-eta').textContent = d.static_fires.c_star_efficiency.toFixed(3);
}

function redraw(): void {
  if (!data) return;
  focusFigure($('va-focus'), data.certified[selected]);
  fireFigure($('va-fires'), data.static_fires.fires);
}

/** Build the view the first time it is shown; `base` is the site's base URL. */
export async function initValidation(base: string): Promise<void> {
  if (started) {
    if (data) requestAnimationFrame(redraw);
    return;
  }
  started = true;
  trackRail($('validation'));
  const status = $('va-status');
  status.hidden = false;
  try {
    const res = await fetch(`${base}validation.json`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    data = (await res.json()) as ValidationData;
  } catch (err) {
    status.textContent = `Could not load the validation data (${(err as Error).message}). Run hotfire validate for the same tables.`;
    status.classList.add('error');
    started = false;
    return;
  }
  status.hidden = true;
  document.querySelectorAll('#validation .va-wait').forEach((n) => n.classList.remove('va-wait'));
  summary(data);
  ledger(data);
  selectMotor(0);
  fireFigure($('va-fires'), data.static_fires.fires);
  $('va-fire-tables').innerHTML = fireTable(data.static_fires.fires);
  let timer = 0;
  let lastW = 0;
  new ResizeObserver(() => {
    const w = $('va-focus').clientWidth;
    if (Math.abs(w - lastW) < 2) return;
    lastW = w;
    clearTimeout(timer);
    timer = window.setTimeout(redraw, 120);
  }).observe($('va-focus'));
}

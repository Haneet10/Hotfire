// The post-fire report sheet: one printable page that reads like a motor
// manufacturer's data sheet. Charts are SVG drawn at the sheet's real width (so
// text stays crisp and the same size on a phone and on paper), and redrawn on
// resize. Everything here is presentation; the numbers come from report.ts.

import { niceCeil } from './chart';
import { sampleRate } from './capture';
import { REASON_TEXT, State } from './interlock';
import { engImpulse, engText, type FullReport } from './report';

const SVG = 'http://www.w3.org/2000/svg';
const LETTERS = 'ABCDEFGHIJKLMNO';

const esc = (s: string): string => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const f1 = (x: number): string => x.toFixed(1);
const pct = (ratio: number): string => {
  const d = 100 * (ratio - 1);
  if (Math.abs(d) < 0.05) return '0.0 %';
  return `${d >= 0 ? '+' : '−'}${Math.abs(d).toFixed(1)} %`;
};

/** Short, stable id for a record: FNV-1a over its thrust samples. */
export function reportId(r: FullReport): string {
  let h = 0x811c9dc5;
  for (const x of r.capture.thrust) {
    h ^= Math.round(x * 100) & 0xffff;
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return `HF-${(h >>> 16).toString(16).toUpperCase().padStart(4, '0')}`;
}

function niceStep(span: number, target: number): number {
  const raw = span / target;
  const p = 10 ** Math.floor(Math.log10(raw));
  const m = raw / p;
  return (m < 1.5 ? 1 : m < 3.5 ? 2 : m < 7.5 ? 5 : 10) * p;
}

function el<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number>, parent?: Element): SVGElementTagNameMap[K] {
  const e = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  parent?.appendChild(e);
  return e;
}

function text(parent: Element, x: number, y: number, s: string, cls: string, anchor = 'start'): SVGTextElement {
  const t = el('text', { x, y, class: cls, 'text-anchor': anchor }, parent);
  t.textContent = s;
  return t;
}

function path(xs: number[], ys: number[]): string {
  let d = '';
  for (let i = 0; i < xs.length; i++) d += `${i ? 'L' : 'M'}${xs[i].toFixed(1)} ${ys[i].toFixed(1)}`;
  return d;
}

// ------------------------------------------------------------------ figures

/** Impulse classes around this motor's, as equal bands (each letter doubles). */
function classLadder(host: HTMLElement, r: FullReport): void {
  const W = host.clientWidth || 600;
  const H = 46;
  const mc = r.burn.motorClass;
  const idx = Math.max(0, LETTERS.indexOf(mc.letter));
  const lo = Math.max(0, Math.min(idx - 2, LETTERS.length - 5));
  const svg = el('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': `Impulse class: ${Math.round(mc.fraction * 100)} % of the way through class ${mc.letter}` });
  const bw = W / 5;
  for (let k = 0; k < 5; k++) {
    const n = lo + k;
    const x = k * bw;
    const cur = n === idx;
    el('rect', { x: x + 0.5, y: 14.5, width: bw - 1, height: 14, class: cur ? 'cl-band cur' : 'cl-band' }, svg);
    text(svg, x + bw / 2, 25, LETTERS[n], cur ? 'cl-letter cur' : 'cl-letter', 'middle');
    if (k > 0) text(svg, x, 42, `${2.5 * 2 ** (n - 1)}`, 'cl-edge', 'middle');
  }
  if (LETTERS.indexOf(mc.letter) >= 0) {
    const x = (idx - lo + mc.fraction) * bw;
    el('path', { d: `M${x} 13 l-4.5 -7 h9 z`, class: 'cl-mark' }, svg);
  }
  text(svg, W, 42, 'N·s', 'cl-edge', 'end');
  host.replaceChildren(svg);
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

function axes(svg: SVGSVGElement, f: Frame, yStep: number, xStep: number, yUnit: string, xLabels = true): void {
  const g = el('g', { class: 'ax' }, svg);
  for (let y = Math.ceil(f.y0 / yStep) * yStep; y <= f.y1 + 1e-9; y += yStep) {
    const Y = sy(f, y);
    el('line', { x1: f.l, x2: f.W - f.r, y1: Y, y2: Y, class: Math.abs(y) < 1e-9 ? 'ax-zero' : 'ax-grid' }, g);
    text(g, f.l - 8, Y + 3.5, `${+y.toFixed(6)}`, 'ax-num', 'end');
  }
  text(g, f.l - 8, f.t - 6, yUnit, 'ax-unit', 'end');
  if (!xLabels) return;
  for (let x = Math.ceil(f.x0 / xStep) * xStep; x <= f.x1 + 1e-9; x += xStep) {
    const X = sx(f, x);
    el('line', { x1: X, x2: X, y1: f.H - f.b, y2: f.H - f.b + 4, class: 'ax-tick' }, g);
    text(g, X, f.H - f.b + 17, `${+x.toFixed(3)}`, 'ax-num', 'middle');
  }
  text(g, f.W - f.r, f.H - f.b + 30, 's from burn start', 'ax-unit', 'end');
}

function thrustFigure(host: HTMLElement, r: FullReport, compact: boolean): void {
  const { burn, comparison: cmp, capture: c } = r;
  const W = host.clientWidth || 640;
  const H = compact ? 230 : 290;
  const span = burn.burnTime;
  const pad = Math.max(0.12, span * 0.18);
  const peakModel = cmp ? Math.max(...cmp.predicted) : 0;
  const fr: Frame = { W, H, l: 46, r: 14, t: 22, b: 40, x0: -pad, x1: span + pad * 1.6, y0: 0, y1: niceCeil(Math.max(burn.peakThrust, peakModel) * 1.12) };
  const svg = el('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': `Thrust against time: ${burn.designation}, peak ${f1(burn.peakThrust)} N, burn time ${burn.burnTime.toFixed(2)} s${cmp ? `, ${pct(cmp.impulseRatio)} impulse against the model` : ''}` });
  // Burn window, under everything.
  el('rect', { x: sx(fr, 0), y: fr.t, width: sx(fr, span) - sx(fr, 0), height: H - fr.t - fr.b, class: 'fg-window' }, svg);
  axes(svg, fr, niceStep(fr.y1, compact ? 4 : 5), niceStep(fr.x1 - fr.x0, compact ? 4 : 7), 'N');
  // 5 % threshold and average thrust.
  const thr = 0.05 * burn.peakThrust;
  el('line', { x1: fr.l, x2: W - fr.r, y1: sy(fr, thr), y2: sy(fr, thr), class: 'fg-thr' }, svg);
  text(svg, W - fr.r - 2, sy(fr, thr) - 5, '5 % of peak', 'fg-note', 'end');
  const ya = sy(fr, burn.averageThrust);
  el('line', { x1: sx(fr, 0), x2: sx(fr, span), y1: ya, y2: ya, class: 'fg-avg' }, svg);
  // Data: measured (and the model) in the plotted window.
  const xs: number[] = [];
  const ys: number[] = [];
  const ms: number[] = [];
  const t0 = burn.tStart;
  for (let i = 0; i < c.t.length; i++) {
    const x = c.t[i] - t0;
    if (x < fr.x0 || x > fr.x1) continue;
    xs.push(sx(fr, x));
    ys.push(sy(fr, Math.max(fr.y0, c.thrust[i] - burn.baseline)));
  }
  if (cmp) {
    const mx: number[] = [];
    for (let i = 0; i < cmp.t.length; i++) {
      const x = cmp.t[i] - t0;
      if (x < fr.x0 || x > fr.x1) continue;
      mx.push(sx(fr, x));
      ms.push(sy(fr, cmp.predicted[i]));
    }
    el('path', { d: path(mx, ms), class: 'fg-model' }, svg);
  }
  el('path', { d: path(xs, ys), class: 'fg-meas draw', pathLength: 1 }, svg);
  // Annotations: average, peak, window edges.
  const tag = (x: number, y: number, s: string, anchor: string) => {
    const t = text(svg, x, y, s, 'fg-tag', anchor);
    t.setAttribute('paint-order', 'stroke');
  };
  tag(sx(fr, span * 0.5), ya + 16, `avg ${f1(burn.averageThrust)} N`, 'middle');
  const px = sx(fr, burn.timeToPeak);
  const py = sy(fr, burn.peakThrust);
  el('circle', { cx: px, cy: py, r: 3.2, class: 'fg-peak' }, svg);
  tag(Math.min(px, W - 90), py - 9, `peak ${f1(burn.peakThrust)} N`, 'middle');
  for (const [x, s, a] of [
    [0, '0', 'start'],
    [span, `${span.toFixed(3)} s`, 'end'],
  ] as const) {
    const X = sx(fr, x);
    el('line', { x1: X, x2: X, y1: fr.t, y2: H - fr.b, class: 'fg-edge' }, svg);
    if (x) text(svg, X - 4, fr.t + 12, s, 'fg-note', a);
  }
  host.replaceChildren(svg);
}

function residualFigure(host: HTMLElement, r: FullReport): void {
  const cmp = r.comparison!;
  const W = host.clientWidth || 640;
  const H = 104;
  const res = cmp.measured.map((m, i) => m - cmp.predicted[i]);
  const span = r.burn.burnTime;
  const pad = Math.max(0.12, span * 0.18);
  const lim = niceCeil(Math.max(1, ...res.map(Math.abs)) * 1.1);
  const fr: Frame = { W, H, l: 46, r: 14, t: 16, b: 10, x0: -pad, x1: span + pad * 1.6, y0: -lim, y1: lim };
  const svg = el('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': `Measured minus model: rms ${(100 * cmp.nrmse).toFixed(1)} % of average thrust` });
  el('rect', { x: sx(fr, 0), y: fr.t, width: sx(fr, span) - sx(fr, 0), height: H - fr.t - fr.b, class: 'fg-window' }, svg);
  axes(svg, fr, lim, 1, 'N', false);
  const xs: number[] = [];
  const ys: number[] = [];
  cmp.t.forEach((t, i) => {
    const x = t - r.burn.tStart;
    if (x < fr.x0 || x > fr.x1) return;
    xs.push(sx(fr, x));
    ys.push(sy(fr, res[i]));
  });
  if (xs.length > 1) {
    const z = sy(fr, 0);
    el('path', { d: `${path(xs, ys)}L${xs[xs.length - 1]} ${z}L${xs[0]} ${z}Z`, class: 'fg-res-fill' }, svg);
    el('path', { d: path(xs, ys), class: 'fg-res' }, svg);
  }
  host.replaceChildren(svg);
}

// ------------------------------------------------------------------ sheet

export interface SheetMeta {
  motorName: string | null;
  version: string;
  date: Date;
}

const ORIGIN_TEXT = { live: 'live, this console', file: 'file', sample: 'sample capture' } as const;

export function renderSheet(host: HTMLElement, r: FullReport, meta: SheetMeta): void {
  const { burn, comparison: cmp, capture: c, eng } = r;
  const mc = burn.motorClass;
  const id = reportId(r);
  const date = meta.date.toLocaleDateString('en-CA', { year: 'numeric', month: 'short', day: 'numeric' });
  const rate = sampleRate(c);
  const relay = c.fireTime;
  const events = c.events.filter((e) => relay === null || e.t >= relay - 12);
  const engImp = engImpulse(eng);
  const engLines = engText(eng).split('\n').filter((l) => l && !l.startsWith(';'));
  const engShown = [...engLines.slice(0, 6), '   ⋮', ...engLines.slice(-2)];
  const row = (label: string, meas: string, model: string, delta: string, warn = false) =>
    `<tr><th scope="row">${label}</th><td>${meas}</td><td>${model}</td><td class="${warn ? 'warn' : ''}">${delta}</td></tr>`;
  const p = cmp?.prediction;
  const deltaWarn = (ratio: number) => Math.abs(ratio - 1) >= 0.05;

  host.innerHTML = `
    <header class="sh-head">
      <span class="sh-kicker">Static-fire test report</span>
      <span class="sh-id">${id} · ${esc(date)}</span>
    </header>
    <section class="sh-hero">
      <div class="sh-desig">
        <span class="sh-letter">${esc(burn.designation)}</span>
        <span class="sh-desig-note">${Math.round(mc.fraction * 100)} % into the ${esc(mc.letter)} class${meta.motorName ? ` · ${esc(meta.motorName)}` : ''}</span>
      </div>
      <div class="sh-ladder" data-fig="ladder"></div>
    </section>
    <dl class="sh-figures">
      <div><dt>Total impulse</dt><dd>${f1(burn.totalImpulse)}<small>N·s</small></dd></div>
      <div><dt>Average thrust</dt><dd>${f1(burn.averageThrust)}<small>N</small></dd></div>
      <div><dt>Peak thrust</dt><dd>${f1(burn.peakThrust)}<small>N</small></dd></div>
      <div><dt>Burn time</dt><dd>${burn.burnTime.toFixed(3)}<small>s</small></dd></div>
      <div><dt>Specific impulse</dt><dd>${burn.specificImpulse ? f1(burn.specificImpulse) : '—'}<small>${burn.specificImpulse ? 's' : ''}</small></dd></div>
      <div><dt>Ignition delay</dt><dd>${burn.ignitionDelay !== null ? Math.round(burn.ignitionDelay * 1000) : '—'}<small>${burn.ignitionDelay !== null ? 'ms' : ''}</small></dd></div>
    </dl>
    <figure class="sh-fig">
      <figcaption><span><b>Fig. 1</b> Thrust${cmp ? ', measured against the ballistics model' : ''}</span>
        <span class="sh-legend" aria-hidden="true"><i class="lg-meas"></i>measured${cmp ? '<i class="lg-model"></i>model' : ''}<i class="lg-window"></i>burn window</span>
      </figcaption>
      <div class="sh-plot" data-fig="thrust"></div>
    </figure>
    ${
      cmp
        ? `<figure class="sh-fig sh-fig-res">
      <figcaption><span><b>Fig. 2</b> Measured minus model, ${(100 * cmp.nrmse).toFixed(1)} % rms of average thrust</span></figcaption>
      <div class="sh-plot" data-fig="residual"></div>
    </figure>`
        : ''
    }
    <div class="sh-cols">
      <section>
        <h2>Measured against the model</h2>
        ${
          cmp && p
            ? `<table class="sh-table">
          <thead><tr><th scope="col"><span class="visually-hidden">Quantity</span></th><th scope="col">Measured</th><th scope="col">Model</th><th scope="col">Δ</th></tr></thead>
          <tbody>
            ${row('Total impulse', `${f1(burn.totalImpulse)} N·s`, `${f1(p.totalImpulse)} N·s`, pct(cmp.impulseRatio), deltaWarn(cmp.impulseRatio))}
            ${row('Average thrust', `${f1(burn.averageThrust)} N`, `${f1(p.averageThrust)} N`, pct(cmp.averageRatio), deltaWarn(cmp.averageRatio))}
            ${row('Peak thrust', `${f1(burn.peakThrust)} N`, `${f1(p.peakThrust)} N`, pct(cmp.peakRatio), deltaWarn(cmp.peakRatio))}
            ${row('Burn time', `${burn.burnTime.toFixed(3)} s`, `${p.burnTime.toFixed(3)} s`, pct(cmp.burnTimeRatio), deltaWarn(cmp.burnTimeRatio))}
          </tbody>
        </table>
        <p class="sh-note">Model aligned on the 5 % rise, then shifted ${cmp.lag >= 0 ? '+' : '−'}${Math.abs(cmp.lag * 1000).toFixed(0)} ms by least squares to absorb load-cell lag. Differences over 5 % are marked.</p>`
            : `<p class="sh-note">No model overlay for this record. Turn on “Model overlay” if this is the ${esc(meta.motorName ?? 'preset')} motor.</p>`
        }
      </section>
      <section>
        <h2>Interlock sequence</h2>
        ${
          events.length
            ? `<ol class="sh-events">${events
                .map((e) => {
                  const dt = relay !== null ? e.t - relay : e.t;
                  const tl = relay !== null ? `T${dt >= 0 ? '+' : '−'}${Math.abs(dt).toFixed(2)}` : `${e.t.toFixed(2)} s`;
                  const refused = e.from === e.to;
                  return `<li class="${refused ? 'refused' : ''}"><time>${tl}</time><b>${refused ? `${State[e.to]} refused` : `${State[e.from]} → ${State[e.to]}`}</b><span>${esc(REASON_TEXT[e.reason as keyof typeof REASON_TEXT] ?? '')}</span></li>`;
                })
                .join('')}</ol>`
            : '<p class="sh-note">This record has no interlock events (a CSV without event lines, or a capture started mid-test).</p>'
        }
      </section>
    </div>
    <div class="sh-cols">
      <section>
        <h2>Record and data quality</h2>
        <dl class="sh-kv">
          <div><dt>Record</dt><dd>${esc(c.name)}</dd></div>
          <div><dt>Source</dt><dd>${ORIGIN_TEXT[c.origin]}</dd></div>
          <div><dt>Samples</dt><dd>${c.t.length.toLocaleString('en-CA')} at ${Number.isFinite(rate) ? rate.toFixed(1) : '—'} Hz</dd></div>
          <div><dt>Noise floor</dt><dd>${burn.noiseRms.toFixed(3)} N rms</dd></div>
          <div><dt>Baseline removed</dt><dd>${(Math.abs(burn.baseline) < 5e-4 ? 0 : burn.baseline).toFixed(3)} N</dd></div>
          <div><dt>Lost frames</dt><dd>${c.decodeErrors + c.dropped ? `${c.decodeErrors} corrupt, ${c.dropped} dropped` : 'none'}</dd></div>
          <div><dt>Peak case temp</dt><dd>${burn.peakTemp !== null ? `${f1(burn.peakTemp)} °C` : '—'}</dd></div>
          <div><dt>Calibration</dt><dd>${c.hello ? `${c.hello.countsPerNewton.toFixed(1)} counts/N` : c.calibrated ? 'from CSV' : 'none: raw counts'}</dd></div>
        </dl>
      </section>
      <section>
        <h2>RASP thrust curve</h2>
        <pre class="sh-eng" aria-label="Start of the .eng file">${esc(engShown.join('\n'))}</pre>
        <p class="sh-note">${eng.t.length} of ${eng.sourcePoints} points kept (Ramer-Douglas-Peucker), ${f1(engImp)} N·s, ${pct(engImp / burn.totalImpulse)} against the full record. ${eng.diameterMm ? `Case ${eng.diameterMm} × ${eng.lengthMm} mm, ${eng.totalKg.toFixed(3)} kg loaded.` : 'Case size unknown: edit the header before use.'}</p>
      </section>
    </div>
    <footer class="sh-foot">
      <span>Reduced per NFPA 1125: burn time between 5 % of peak crossings, trapezoidal impulse, baseline from the quiet pre-fire window.</span>
      <span>Hotfire ${esc(meta.version)} · github.com/Haneet10/Hotfire</span>
    </footer>`;
  drawFigures(host, r);
}

/** (Re)draw the SVG figures at the sheet's current width. */
export function drawFigures(host: HTMLElement, r: FullReport): void {
  const compact = host.clientWidth < 560;
  const q = (k: string) => host.querySelector<HTMLElement>(`[data-fig="${k}"]`);
  const ladder = q('ladder');
  const thrust = q('thrust');
  const residual = q('residual');
  if (ladder) classLadder(ladder, r);
  if (thrust) thrustFigure(thrust, r, compact);
  if (residual && r.comparison) residualFigure(residual, r);
}

/** The Build view: wiring diagram with traced nets, BOM, cell sizing and the range checklist. */
import { allStepIds, loadTicks, PHASES, progress, saveTicks, STORAGE_KEY } from './checklist';
import { CAPACITIES, fmtN, RATED_OUTPUTS, sizeCell } from './sizing';
import { BOM, PINS, wiringSvg } from './wiring';

const $ = <T extends HTMLElement = HTMLElement>(id: string) => document.getElementById(id) as T;

function esc(s: string): string {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}
/** Escape, then turn `code` spans into <code>. */
function inline(s: string): string {
  return esc(s).replace(/`([^`]+)`/g, '<code>$1</code>');
}

let built = false;

export interface HardwareOptions {
  /** Expected peak thrust, N (the motor model's). */
  peakN: number;
  download: (name: string, body: string, type: string) => void;
}

/** Build the view once, the first time it is shown. */
export function initHardware(opts: HardwareOptions): void {
  if (built) return;
  built = true;
  buildWiring();
  buildBom(opts);
  buildSizer(opts.peakN);
  buildChecklist();
  trackSections();
}

/** Contents rail follows the section in view. */
function trackSections(): void {
  const links = [...document.querySelectorAll<HTMLAnchorElement>('.hw-index a')];
  const seen = new Map<string, boolean>();
  const io = new IntersectionObserver(
    (entries) => {
      for (const e of entries) seen.set(e.target.id, e.isIntersecting);
      const first = links.find((a) => seen.get(a.hash.slice(1)));
      if (!first) return;
      for (const a of links) a.setAttribute('aria-current', String(a === first));
      const rail = first.parentElement!;
      if (rail.scrollWidth > rail.clientWidth) rail.scrollTo({ left: first.offsetLeft - rail.offsetLeft - 12, behavior: 'smooth' });
    },
    { rootMargin: '-160px 0px -55% 0px' },
  );
  document.querySelectorAll('.hw-sec').forEach((s) => io.observe(s));
}

// ------------------------------------------------------------------ wiring

function buildWiring(): void {
  const host = $('wiring');
  host.innerHTML = wiringSvg();
  const svg = host.querySelector('svg')!;
  const body = $('pin-table').querySelector('tbody')!;
  body.innerHTML = PINS.map(
    (p) =>
      `<tr data-net="${p.net}" tabindex="0"><td class="num"><b>IO${p.gpio}</b></td><td>${esc(p.signal)}</td><td class="mono">${esc(p.to)}</td><td class="wide muted">${esc(p.note)}</td></tr>`,
  ).join('');

  const light = (id: string | null) => {
    if (id) svg.dataset.lit = id;
    else delete svg.dataset.lit;
    svg.querySelectorAll<SVGGElement>('.net').forEach((g) => g.classList.toggle('lit', g.dataset.net === id));
    body.querySelectorAll<HTMLTableRowElement>('tr').forEach((r) => r.classList.toggle('lit', r.dataset.net === id));
  };
  const from = (e: Event) => (e.target as Element).closest<HTMLElement | SVGGElement>('[data-net]')?.dataset.net ?? null;
  svg.addEventListener('pointerover', (e) => light(from(e)));
  svg.addEventListener('pointerleave', () => light(null));
  body.addEventListener('pointerover', (e) => light(from(e)));
  body.addEventListener('pointerleave', () => light(null));
  body.addEventListener('focusin', (e) => light(from(e)));
  body.addEventListener('focusout', () => light(null));
}

// ------------------------------------------------------------------ BOM

function csvCell(s: string | number): string {
  const t = String(s);
  return /[",\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t;
}

export function bomCsv(): string {
  const rows = [['Ref', 'Part', 'Spec', 'Qty', 'Why'], ...BOM.map((p) => [p.ref, p.part, p.spec, p.qty, p.why])];
  return rows.map((r) => r.map(csvCell).join(',')).join('\n') + '\n';
}

function buildBom(opts: HardwareOptions): void {
  $('bom-table').querySelector('tbody')!.innerHTML = BOM.map(
    (p) =>
      `<tr><th scope="row" class="mono">${esc(p.ref)}</th><td><span class="bom-part">${esc(p.part)}</span><span class="bom-why">${esc(p.why)}</span></td><td class="mono muted">${esc(p.spec)}</td><td class="num">${p.qty}</td></tr>`,
  ).join('');
  $('hw-parts').textContent = String(BOM.length);
  $('bom-csv').addEventListener('click', () => opts.download('hotfire-bom.csv', bomCsv(), 'text/csv'));
}

// ------------------------------------------------------------------ sizer

function segmented(host: HTMLElement, name: string, values: readonly number[], unit: string, initial: number, onChange: (v: number) => void): void {
  for (const v of values) {
    const id = `${name}-${String(v).replace('.', '_')}`;
    host.insertAdjacentHTML(
      'beforeend',
      `<input type="radio" name="${name}" id="${id}" value="${v}" ${v === initial ? 'checked' : ''} class="visually-hidden"><label for="${id}">${v}<small>${unit}</small></label>`,
    );
  }
  host.addEventListener('change', (e) => onChange(Number((e.target as HTMLInputElement).value)));
}

function buildSizer(modelPeak: number): void {
  const state = { cap: 100, out: 2, peak: Math.round(modelPeak) };
  const peakIn = $<HTMLInputElement>('peak-in');
  peakIn.value = String(state.peak);

  const update = () => {
    let r;
    try {
      r = sizeCell({ capacityKg: state.cap, ratedMvPerV: state.out }, state.peak);
    } catch {
      $('sz-verdict').textContent = 'Enter a peak thrust above zero.';
      $('sz-verdict').dataset.verdict = 'undersized';
      return;
    }
    $('sz-cpn').textContent = r.countsPerNewton.toLocaleString('en-US', { maximumFractionDigits: 0 });
    $('sz-noise').textContent = `${fmtN(r.noiseN)} rms`;
    $('sz-margin').textContent = `${r.margin.toFixed(1)}×`;
    $('sz-range').textContent = `${(r.peakRange * 100).toFixed(1)} %`;
    $('sz-verdict').textContent = r.message;
    $('sz-verdict').dataset.verdict = r.verdict;
    // Bar: scale to 1.5 × capacity (a typical safe overload), so the cell's
    // capacity sits two thirds along and the peak is drawn against it.
    const scale = Math.max(r.capacityN * 1.5, state.peak * 1.1);
    $('cap-peak').style.transform = `scaleX(${Math.min(1, state.peak / scale)})`;
    $('cap-cap').style.left = `${(r.capacityN / scale) * 100}%`;
    $('cap-scale-mid').textContent = `capacity ${Math.round(r.capacityN)} N`;
    $('cap-scale-mid').style.left = `${(r.capacityN / scale) * 100}%`;
    $('cap-scale-max').textContent = `${Math.round(scale)} N`;
    $('peak-hint').textContent =
      state.peak === Math.round(modelPeak) ? 'From the ballistics model of the KNSB H motor.' : `The model's H motor peaks at ${Math.round(modelPeak)} N.`;
  };

  segmented($('cap-seg'), 'cap', CAPACITIES, 'kg', state.cap, (v) => {
    state.cap = v;
    update();
  });
  segmented($('out-seg'), 'out', RATED_OUTPUTS, 'mV/V', state.out, (v) => {
    state.out = v;
    update();
  });
  peakIn.addEventListener('input', () => {
    state.peak = Number(peakIn.value);
    update();
  });
  update();
}

// ------------------------------------------------------------------ checklist

function readStore(): string | null {
  try {
    return localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}
function writeStore(v: string): void {
  try {
    localStorage.setItem(STORAGE_KEY, v);
  } catch {
    /* private mode: ticks last for this visit */
  }
}

function buildChecklist(): void {
  const ticks = loadTicks(readStore());
  const host = $('checklist');
  host.innerHTML = PHASES.map(
    (ph, i) => `
    <section class="chk-phase" aria-labelledby="ph-${ph.id}">
      <header><span class="hw-num">${String.fromCharCode(65 + i)}</span><h3 id="ph-${ph.id}">${esc(ph.title)}</h3><span class="chk-n" data-phase="${ph.id}"></span></header>
      <ul>${ph.steps
        .map((st) => {
          const id = `${ph.id}.${st.id}`;
          return `<li><input type="checkbox" id="c-${id}" data-id="${id}" ${ticks.has(id) ? 'checked' : ''}><label for="c-${id}"><span class="chk-box" aria-hidden="true"><svg viewBox="0 0 14 14"><path d="M3 7.5l2.6 2.6L11 4.4"/></svg></span><span class="chk-text">${inline(st.text)}${st.why ? `<small>${inline(st.why)}</small>` : ''}</span></label></li>`;
        })
        .join('')}</ul>
    </section>`,
  ).join('');

  const total = allStepIds().length;
  const render = () => {
    const all = progress(ticks);
    $('chk-count').textContent = `${all.done} of ${total} done`;
    $('chk-meter').style.transform = `scaleX(${all.done / total})`;
    $<HTMLButtonElement>('chk-clear').disabled = all.done === 0;
    for (const ph of PHASES) {
      const p = progress(ticks, ph);
      const el = host.querySelector<HTMLElement>(`.chk-n[data-phase="${ph.id}"]`)!;
      el.textContent = `${p.done}/${p.total}`;
      el.classList.toggle('complete', p.done === p.total);
    }
  };
  host.addEventListener('change', (e) => {
    const box = e.target as HTMLInputElement;
    if (box.checked) ticks.add(box.dataset.id!);
    else ticks.delete(box.dataset.id!);
    writeStore(saveTicks(ticks));
    render();
  });
  $('chk-clear').addEventListener('click', () => {
    ticks.clear();
    host.querySelectorAll<HTMLInputElement>('input[type=checkbox]').forEach((b) => (b.checked = false));
    writeStore(saveTicks(ticks));
    render();
  });
  // Print the checklist on its own; the browser's own Print still prints the whole guide.
  $('chk-print').addEventListener('click', () => {
    document.body.dataset.print = 'checklist';
    window.print();
  });
  window.addEventListener('afterprint', () => delete document.body.dataset.print);
  render();
}

import '@fontsource/inter/400.css';
import '@fontsource/inter/600.css';
import '@fontsource/inter/700.css';
import '@fontsource/ibm-plex-mono/400.css';
import '@fontsource/ibm-plex-mono/500.css';
import './styles.css';

import { fromFile, fromWire, toCsv, type Capture } from './capture';
import { StripChart } from './chart';
import { Cmd, REASON_TEXT, State } from './interlock';
import { encode, Flag } from './protocol';
import { BridgeSource, SerialSource, serialSupported, SimSource, type Kind, type Source } from './sources';
import { buildReport, engText, prediction, type FullReport } from './report';
import { initHardware } from './hardware';
import { drawFigures, renderSheet } from './sheet';
import { MOTOR } from './stand';
import { Telemetry, type LogEvent } from './telemetry';

const $ = <T extends HTMLElement = HTMLElement>(id: string) => document.getElementById(id) as T;
const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;

const tel = new Telemetry();
tel.propellantMassKg = MOTOR.propellant_mass_kg;
const chart = new StripChart($<HTMLCanvasElement>('chart'), tel);

// ------------------------------------------------------------------ source + link

let source: Source | null = null;
let inControl = false;
let seq = 0;
let linkOk = false;
let linkText = 'connecting…';

function sendCmd(cmd: Cmd): void {
  if (!source?.canCommand()) return;
  seq = (seq + 1) & 0xffff;
  source.send(encode({ type: 'command', seq, tUs: 0, command: cmd }));
}

// The console's heartbeat. The board disarms by itself if this stops (tab closed,
// browser throttling a background tab, cable pulled), which is the point.
setInterval(() => sendCmd(Cmd.HEARTBEAT), 200);

async function useSource(kind: Kind, arg?: string): Promise<void> {
  source?.stop();
  source = null;
  tel.reset();
  closeCover();
  demoAbort();
  document.querySelectorAll<HTMLButtonElement>('[data-source]').forEach((b) => b.setAttribute('aria-checked', String(b.dataset.source === kind)));
  $('connect').hidden = kind === 'sim';
  $('bridge-form').hidden = kind !== 'bridge';
  document.querySelector<HTMLElement>('.serial-row')!.hidden = kind !== 'serial';
  $('demo').hidden = kind === 'serial';
  const next: Source | null = kind === 'sim' ? new SimSource() : kind === 'bridge' && arg ? new BridgeSource(arg) : kind === 'serial' && arg === 'go' ? new SerialSource() : null;
  if (!next) {
    linkOk = false;
    linkText = kind === 'bridge' ? 'not connected · enter the bridge address' : 'not connected · choose the USB port';
    inControl = false;
    render();
    return;
  }
  try {
    await next.start({
      bytes: (b) => tel.feed(b),
      status: (text, ok) => {
        linkText = text;
        linkOk = ok;
      },
      control: (mine, note) => {
        inControl = mine;
        $('control-meta').textContent = note;
      },
      notice: (text) => benchMsg(text),
    });
    source = next;
  } catch (err) {
    linkOk = false;
    linkText = 'not connected';
    benchMsg((err as Error).message);
  }
  render();
}

document.querySelectorAll<HTMLButtonElement>('[data-source]').forEach((b) =>
  b.addEventListener('click', () => {
    const kind = b.dataset.source as Kind;
    void useSource(kind, kind === 'bridge' ? undefined : undefined);
    if (kind !== 'sim') $('connect').scrollIntoView({ block: 'nearest', behavior: reduced ? 'auto' : 'smooth' });
  }),
);
$('bridge-form').addEventListener('submit', (e) => {
  e.preventDefault();
  void useSource('bridge', $<HTMLInputElement>('bridge-url').value.trim());
});
$('serial-connect').addEventListener('click', () => void useSource('serial', 'go'));
if (!serialSupported()) {
  $<HTMLButtonElement>('serial-connect').disabled = true;
  $('serial-note').textContent = 'This browser has no Web Serial. Use Chrome or Edge on desktop, or the bridge.';
}

// ------------------------------------------------------------------ bench (sim hands)

let msgTimer = 0;
function benchMsg(text: string): void {
  const el = $('bench-msg');
  el.textContent = text;
  clearTimeout(msgTimer);
  msgTimer = window.setTimeout(() => (el.textContent = ''), 6000);
}

async function hand(fn: () => Promise<void>): Promise<void> {
  try {
    await fn();
  } catch (err) {
    benchMsg((err as Error).message);
  }
  render();
}

$('key').addEventListener('click', () => {
  const v = source?.hands?.view();
  if (v) void hand(() => source!.hands!.setKey(!v.key));
});
$('igniter').addEventListener('click', () => void hand(() => source!.hands!.setIgniter(true)));
$('reload').addEventListener('click', () => void hand(() => source!.hands!.reload()));
$('tc').addEventListener('click', () => {
  const v = source?.hands?.view();
  if (v) void hand(() => source!.hands!.setThermocouple(v.tcUnplugged));
});

// ------------------------------------------------------------------ guarded controls

let coverOpen = false;
let coverTimer = 0;
let holdStart: number | null = null;
const HOLD_MS = 1000;

function openCover(): void {
  coverOpen = true;
  $('cover').setAttribute('aria-pressed', 'true');
  $('fire-guard').classList.add('open');
  clearTimeout(coverTimer);
  coverTimer = window.setTimeout(closeCover, 15000);
  render();
}
function closeCover(rerender = true): void {
  coverOpen = false;
  holdStart = null;
  $('cover').setAttribute('aria-pressed', 'false');
  $('fire-guard').classList.remove('open');
  if (rerender) render();
}
$('cover').addEventListener('click', () => (coverOpen ? closeCover() : openCover()));

const fireBtn = $<HTMLButtonElement>('fire');
const startHold = () => {
  if (!fireBtn.disabled) holdStart = performance.now();
};
const endHold = () => {
  holdStart = null;
};
fireBtn.addEventListener('pointerdown', (e) => {
  fireBtn.setPointerCapture(e.pointerId);
  startHold();
});
fireBtn.addEventListener('pointerup', endHold);
fireBtn.addEventListener('pointercancel', endHold);
fireBtn.addEventListener('keydown', (e) => {
  if ((e.key === ' ' || e.key === 'Enter') && !e.repeat) {
    e.preventDefault();
    startHold();
  }
});
fireBtn.addEventListener('keyup', (e) => {
  if (e.key === ' ' || e.key === 'Enter') endHold();
});

function fire(): void {
  holdStart = null;
  sendCmd(Cmd.FIRE);
  closeCover();
}

$('arm').addEventListener('click', () => {
  const live = tel.state === State.ARMED || tel.state === State.COUNTDOWN;
  sendCmd(live ? Cmd.DISARM : Cmd.ARM);
});
const abort = () => {
  sendCmd(Cmd.ABORT);
  closeCover();
  demoAbort();
};
$('abort').addEventListener('click', abort);
$('abort-mobile').addEventListener('click', abort);
$('tare').addEventListener('click', () => sendCmd(Cmd.TARE));

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') abort();
  else if ((e.key === 't' || e.key === 'T') && !(e.target instanceof HTMLInputElement) && !e.metaKey && !e.ctrlKey) toggleTheme();
});

// ------------------------------------------------------------------ demo autosequence

let demoRun = 0;
function demoAbort(): void {
  demoRun++;
  $('demo').textContent = 'Run the demo fire';
}
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

async function demo(): Promise<void> {
  const hands = source?.hands;
  if (!hands) return;
  const run = ++demoRun;
  const btn = $('demo');
  const live = () => run === demoRun;
  const step = async (label: string, fn: () => Promise<void> | void, ms: number) => {
    if (!live()) throw new Error('stopped');
    btn.textContent = label;
    await fn();
    render();
    await wait(ms);
  };
  try {
    const v = hands.view();
    if (v && (!v.motorLoaded || !v.igniter || v.key || tel.state === State.LOCKOUT)) {
      if (v.key) await step('Key off…', () => hands.setKey(false), 500);
      if (v.tcUnplugged) await step('Thermocouple back in…', () => hands.setThermocouple(true), 400);
      if (!v.motorLoaded) await step('Reloading motor…', () => hands.reload(), 600);
      if (!hands.view()?.igniter) await step('Connecting igniter…', () => hands.setIgniter(true), 600);
    }
    await step('Turning the key…', () => hands.setKey(true), 900);
    await step('Arming…', () => sendCmd(Cmd.ARM), 1200);
    if (tel.state !== State.ARMED) throw new Error('not armed');
    await step('Lifting the cover…', () => openCover(), 900);
    await step('Counting down…', () => fire(), 3000);
    await step('Firing…', () => undefined, 1500 + 1600);
    await step('Key off', () => hands.setKey(false), 400);
  } catch {
    /* aborted or refused: the event log says why */
  }
  if (live()) btn.textContent = 'Run it again';
}
$('demo').addEventListener('click', () => {
  if ($('demo').textContent?.endsWith('…')) abort();
  else void demo();
});

// ------------------------------------------------------------------ theme

function toggleTheme(): void {
  const next = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
  document.documentElement.dataset.theme = next;
  try {
    localStorage.setItem('hotfire-theme', next);
  } catch {
    /* private mode */
  }
  applyTheme();
}
function applyTheme(): void {
  const light = document.documentElement.dataset.theme === 'light';
  $('theme').setAttribute('aria-label', light ? 'Switch to dark theme' : 'Switch to light theme');
  document.querySelector('meta[name=theme-color]')!.setAttribute('content', light ? '#f5f0e7' : '#12100e');
  chart.restyle();
}
$('theme').addEventListener('click', toggleTheme);
applyTheme();

// ------------------------------------------------------------------ rendering

const STATE_NOTE: Record<State, string> = {
  [State.SAFE]: 'Relay open. Turn the key and connect an igniter to arm.',
  [State.ARMED]: 'Armed. Lift the cover and hold Fire, or disarm.',
  [State.COUNTDOWN]: 'Countdown. The relay closes at zero. Abort stops it.',
  [State.FIRING]: 'Relay closed. Firing pulse in progress.',
  [State.LOCKOUT]: 'Sensor fault. Fix it and turn the key off to reset.',
};

function fmt(x: number, d = 1): string {
  const v = Math.abs(x) < 0.5 * 10 ** -d ? 0 : x;
  return v.toFixed(d);
}

function lamp(id: string, on: boolean, fault = false): void {
  const el = $(id);
  el.classList.toggle('on', on && !fault);
  el.classList.toggle('fault', fault);
}

let lastState: State | null = null;

/** Text, lamps and enablement: a few times a second, never per frame. */
function render(): void {
  const s = tel.state;
  const connected = linkOk && tel.ring.size > 0;
  $('r-thrust').textContent = connected ? fmt(tel.thrust) : '--';
  $('r-peak').textContent = fmt(tel.peak);
  $('r-impulse').textContent = fmt(tel.impulse);
  $('r-temp').textContent = tel.temp === null ? '--' : fmt(tel.temp);
  $('chart-empty').hidden = tel.ring.size > 0;

  const stateEl = $('state');
  if (s !== lastState) {
    lastState = s;
    stateEl.dataset.state = String(s);
    $('ab-state').dataset.state = String(s);
    $('ab-word').textContent = State[s];
    $('state-word').textContent = State[s];
    $('state-note').textContent = STATE_NOTE[s];
    document.querySelectorAll<HTMLElement>('.rail li').forEach((li) => {
      const n = Number(li.dataset.s);
      li.classList.toggle('done', s !== State.LOCKOUT && n < s);
      li.classList.toggle('now', n === s);
      li.toggleAttribute('aria-current', n === s);
    });
    if (s !== State.ARMED) closeCover(false);
  }

  lamp('l-key', tel.flag(Flag.KEY));
  lamp('l-cont', tel.flag(Flag.CONTINUITY));
  lamp('l-hb', tel.flag(Flag.HEARTBEAT));
  lamp('l-relay', tel.flag(Flag.RELAY));
  lamp('l-tc', connected && !tel.flag(Flag.TC_FAULT), tel.flag(Flag.TC_FAULT));
  lamp('l-link', connected);
  $('l-relay').classList.toggle('hot', tel.flag(Flag.RELAY));

  const can = !!source?.canCommand() && inControl && connected;
  const armed = s === State.ARMED || s === State.COUNTDOWN;
  const arm = $<HTMLButtonElement>('arm');
  arm.textContent = armed ? 'Disarm' : 'Arm';
  arm.disabled = !can || !(s === State.SAFE || armed);
  $<HTMLButtonElement>('cover').disabled = !can || s !== State.ARMED;
  fireBtn.disabled = !can || s !== State.ARMED || !coverOpen;
  $<HTMLButtonElement>('abort').disabled = !source;
  $<HTMLButtonElement>('tare').disabled = !can || s !== State.SAFE;

  const health = $('link-health');
  const lost = tel.dropped + tel.decodeErrors;
  health.textContent = linkOk ? `${linkText} · ${tel.rateHz.toFixed(0)} Hz${lost ? ` · ${lost} lost` : ''}` : linkText;
  health.classList.toggle('ok', linkOk);

  // Bench panel
  const hands = source?.hands ?? null;
  const v = hands?.view() ?? null;
  $('bench-body').classList.toggle('disabled', !v);
  $('bench-meta').textContent = v ? 'your hands, simulated' : source?.kind === 'serial' ? 'the real switches are on the stand' : 'not connected';
  const keyEl = $('key');
  keyEl.setAttribute('aria-checked', String(!!v?.key));
  keyEl.classList.toggle('on', !!v?.key);
  $('key-text').textContent = v?.key ? 'on' : 'off';
  $('ign-text').textContent = v ? (v.igniter ? 'connected, good continuity' : 'open (spent or missing)') : '--';
  $('motor-text').textContent = v ? (v.motorLoaded ? 'loaded, KNSB H-class' : 'spent') : '--';
  $('tc-text').textContent = v ? (v.tcUnplugged ? 'unplugged' : 'plugged in') : '--';
  $('tc').textContent = v?.tcUnplugged ? 'Plug in' : 'Unplug';
  for (const id of ['key', 'igniter', 'reload', 'tc']) $<HTMLButtonElement>(id).disabled = !v || !inControl;
  $<HTMLButtonElement>('igniter').disabled ||= !!v?.igniter;
  $<HTMLButtonElement>('reload').disabled ||= !!v?.motorLoaded;
}

setInterval(render, 250);

function frame(wall: number): void {
  chart.draw(wall);
  // Countdown ring: smooth arc, whole-second numerals.
  if (tel.state === State.COUNTDOWN) {
    const ev = [...tel.events].reverse().find((e) => e.to === State.COUNTDOWN && e.from !== e.to);
    const elapsed = ev ? tel.lastT - ev.t + Math.min((wall - tel.lastArrival) / 1000, 0.05) : 0;
    const left = Math.max(0, 3 - elapsed);
    $('cd-arc').style.strokeDashoffset = String(100 - (left / 3) * 100);
    $('cd-text').textContent = String(Math.ceil(left));
  }
  if (holdStart !== null) {
    const p = Math.min(1, (wall - holdStart) / HOLD_MS);
    $('fire-fill').style.transform = `scaleX(${p})`;
    if (p >= 1) fire();
  } else {
    $('fire-fill').style.transform = 'scaleX(0)';
  }
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);

// ------------------------------------------------------------------ log + report

function clock(t: number): string {
  const m = Math.floor(t / 60);
  return `${String(m).padStart(2, '0')}:${(t - m * 60).toFixed(2).padStart(5, '0')}`;
}

function addEvent(e: LogEvent): void {
  const li = document.createElement('li');
  const refused = e.from === e.to;
  li.className = refused ? 'refused' : `to-${State[e.to].toLowerCase()}`;
  li.innerHTML = `<time></time><b></b><span></span>`;
  li.children[0].textContent = clock(e.t);
  li.children[1].textContent = refused ? State[e.to] : `${State[e.from]} → ${State[e.to]}`;
  li.children[2].textContent = REASON_TEXT[e.reason] ?? `reason ${e.reason}`;
  const list = $('events');
  list.prepend(li);
  while (list.children.length > 40) list.lastElementChild?.remove();
  render();
}
tel.onEvent(addEvent);

tel.onReport(() => {
  const r = tel.report;
  $('report-empty').hidden = !!r;
  $('report-body').hidden = !r;
  if (!r) {
    $('report-empty').textContent = tel.reportError ?? 'No burn yet.';
    return;
  }
  $('rep-desig').textContent = r.designation;
  $('rep-class').textContent = `${Math.round(r.motorClass.fraction * 100)} % into ${r.motorClass.letter}`;
  $('rep-impulse').textContent = `${r.totalImpulse.toFixed(1)} N·s`;
  $('rep-avg').textContent = `${r.averageThrust.toFixed(1)} N`;
  $('rep-peak').textContent = `${r.peakThrust.toFixed(1)} N`;
  $('rep-burn').textContent = `${r.burnTime.toFixed(3)} s`;
  $('rep-isp').textContent = r.specificImpulse ? `${r.specificImpulse.toFixed(1)} s` : '--';
  $('rep-delay').textContent = r.ignitionDelay !== null ? `${Math.round(r.ignitionDelay * 1000)} ms` : '--';
  $('report-body').classList.remove('fresh');
  void $('report-body').offsetWidth;
  $('report-body').classList.add('fresh');
});

// ------------------------------------------------------------------ views

type View = 'console' | 'report' | 'hardware' | 'validation';
const VIEWS: readonly View[] = ['console', 'report', 'hardware', 'validation'];
const VIEW_TITLE: Record<View, string> = { console: 'intro-title', report: 'rv-title', hardware: 'hw-title', validation: 'va-title' };
const VIEW_DOC_TITLE: Record<View, string> = {
  console: 'Hotfire · static-fire console',
  report: 'Post-fire report · Hotfire',
  hardware: 'Build the stand · Hotfire',
  validation: 'Validation · Hotfire',
};
let view: View = 'console';

function showView(next: View, focus = false): void {
  if (next === view && !focus) return;
  view = next;
  document.body.dataset.view = next;
  for (const v of VIEWS) if (v !== next) $(v).hidden = true;
  const on = $(next);
  on.hidden = false;
  on.classList.remove('entering');
  if (!reduced) {
    void on.offsetWidth;
    on.classList.add('entering');
  }
  document.querySelectorAll<HTMLAnchorElement>('.views a').forEach((a) => {
    if (a.dataset.view === next) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  });
  if (next === 'report') {
    $('views-dot').hidden = true;
    if (!current && tel.lastBurn) openCapture(tel.lastBurn);
    else if (current) requestAnimationFrame(() => drawFigures($('sheet'), current!));
  }
  if (next === 'hardware') initHardware({ peakN: Math.max(...MOTOR.thrust_n), download });
  if (next === 'validation') void import('./validation').then((m) => m.initValidation(import.meta.env.BASE_URL));
  document.title = VIEW_DOC_TITLE[next];
  window.scrollTo({ top: 0 });
  if (focus) $(VIEW_TITLE[next]).focus({ preventScroll: true });
}

/** `#hardware` and its section anchors (`#hw-…`) belong to the Build view, `#va-…` to Validation. */
function viewFor(hash: string): View {
  if (hash === '#report') return 'report';
  if (hash === '#hardware' || hash.startsWith('#hw-')) return 'hardware';
  if (hash === '#validation' || hash.startsWith('#va-')) return 'validation';
  return 'console';
}

function route(): void {
  const hash = location.hash;
  const next = viewFor(hash);
  const anchor = hash.startsWith('#hw-') || hash.startsWith('#va-');
  if (next === view && anchor) {
    $(hash.slice(1))?.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'start' });
    return;
  }
  showView(next, true);
  if (anchor) requestAnimationFrame(() => $(hash.slice(1))?.scrollIntoView({ block: 'start' }));
}
window.addEventListener('hashchange', route);

// The console is a safety device: if the stand leaves SAFE while the report is open,
// bring the operator back to the interlock and the abort button.
tel.onEvent((e) => {
  if (view !== 'console' && e.to !== State.SAFE && e.to !== State.LOCKOUT && e.from !== e.to) location.hash = '#console';
});

// ------------------------------------------------------------------ report view

const model = {
  pred: prediction(MOTOR.thrust_n, MOTOR.dt_s),
  propellantKg: MOTOR.propellant_mass_kg,
  caseInfo: { odMm: MOTOR.case_od_mm, lengthMm: MOTOR.case_length_mm, hardwareKg: MOTOR.hardware_mass_kg },
};
let current: FullReport | null = null;

function rvError(msg: string | null): void {
  $('rv-error').hidden = !msg;
  $('rv-error').textContent = msg ?? '';
}

function openCapture(c: Capture, date = new Date()): void {
  let rep: FullReport;
  try {
    rep = buildReport(c, model);
  } catch (err) {
    const m = (err as Error).message;
    rvError(m.startsWith('no burn') ? `${c.name}: no burn in this record. The thrust never rose clear of the noise floor.` : `${c.name}: ${m}`);
    return;
  }
  rvError(null);
  current = rep;
  $('rv-empty').hidden = true;
  const sheet = $('sheet');
  sheet.hidden = false;
  renderSheet(sheet, rep, { motorName: rep.comparison ? MOTOR.name : null, version: `v${__VERSION__}`, date });
  sheet.classList.remove('arrive');
  if (!reduced) {
    void sheet.offsetWidth;
    sheet.classList.add('arrive');
  }
  for (const id of ['rv-eng', 'rv-csv', 'rv-print']) $<HTMLButtonElement>(id).disabled = false;
  $('rv-sub').textContent = `${rep.burn.designation} from ${c.name}. Download the thrust curve for OpenRocket, or print the sheet.`;
}

async function openFile(file: File): Promise<void> {
  if (file.size > 64 * 1024 * 1024) {
    rvError(`${file.name} is ${(file.size / 1048576).toFixed(0)} MB, more than a static fire. Is it the right file?`);
    return;
  }
  try {
    openCapture(fromFile(new Uint8Array(await file.arrayBuffer()), file.name), new Date(file.lastModified));
  } catch (err) {
    rvError(`${file.name}: ${(err as Error).message}`);
  }
}

async function openSample(): Promise<void> {
  try {
    const res = await fetch(`${import.meta.env.BASE_URL}samples/h127-simulated.bin`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    openCapture(fromWire(new Uint8Array(await res.arrayBuffer()), 'h127-simulated.bin', 'sample'));
  } catch (err) {
    rvError(`Could not load the sample capture (${(err as Error).message}). Fire the simulated motor instead.`);
  }
}

function download(name: string, body: string, type: string): void {
  const url = URL.createObjectURL(new Blob([body], { type }));
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
const stem = () => (current?.capture.name ?? 'hotfire').replace(/\.(bin|csv)$/i, '');

$('rv-sample').addEventListener('click', () => void openSample());
$('rv-sample-big').addEventListener('click', () => void openSample());
$('rv-last').addEventListener('click', () => tel.lastBurn && openCapture(tel.lastBurn));
$<HTMLInputElement>('rv-file').addEventListener('change', (e) => {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  if (file) void openFile(file);
  input.value = '';
});
$('rv-eng').addEventListener('click', () => current && download(`${stem()}.eng`, engText(current.eng), 'text/plain'));
$('rv-csv').addEventListener('click', () => current && download(`${stem()}.csv`, toCsv(current.capture), 'text/csv'));
$('rv-print').addEventListener('click', () => window.print());

const desk = $('rv-desk');
desk.addEventListener('dragover', (e) => {
  if (!e.dataTransfer?.types.includes('Files')) return;
  e.preventDefault();
  desk.classList.add('drop');
});
desk.addEventListener('dragleave', (e) => {
  if (e.target === desk || !desk.contains(e.relatedTarget as Node)) desk.classList.remove('drop');
});
desk.addEventListener('drop', (e) => {
  e.preventDefault();
  desk.classList.remove('drop');
  const file = e.dataTransfer?.files[0];
  if (file) void openFile(file);
});

let resizeTimer = 0;
let lastWidth = 0;
new ResizeObserver(() => {
  const w = $('sheet').clientWidth;
  if (!current || view !== 'report' || Math.abs(w - lastWidth) < 2) return;
  lastWidth = w;
  clearTimeout(resizeTimer);
  resizeTimer = window.setTimeout(() => drawFigures($('sheet'), current!), 120);
}).observe($('sheet'));
// Print at paper width, then back.
window.addEventListener('beforeprint', () => current && drawFigures($('sheet'), current));
window.addEventListener('afterprint', () => current && drawFigures($('sheet'), current));

tel.onReport(() => {
  $<HTMLButtonElement>('rv-last').disabled = !tel.lastBurn || !tel.report;
  $('rep-open').hidden = !tel.report;
  if (!tel.report) return;
  if (view === 'report') {
    if (!current || current.capture.origin === 'live') openCapture(tel.lastBurn!);
  } else {
    $('views-dot').hidden = false;
    current = null; // the next visit opens the new burn
  }
});

// ------------------------------------------------------------------ start

// Sticky offsets below the header follow its real height (it wraps on phones).
new ResizeObserver(([e]) => document.documentElement.style.setProperty('--top-h', `${Math.round(e.borderBoxSize[0].blockSize)}px`)).observe(
  document.querySelector('.top')!,
);

const params = new URLSearchParams(location.search);
const bridge = params.get('bridge');
if (bridge) {
  $<HTMLInputElement>('bridge-url').value = bridge;
  void useSource('bridge', bridge);
} else {
  void useSource('sim');
}
document.body.dataset.view = 'console';
for (const id of Object.values(VIEW_TITLE)) $(id).tabIndex = -1;
if (viewFor(location.hash) !== 'console') route();

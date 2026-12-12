/**
 * The stand's wiring, as data and as a drawn schematic.
 *
 * One source for the pin table, the interactive diagram on the Hardware view and the
 * standalone SVGs in `assets/` (scripts/export-wiring.ts). A test reads
 * `firmware/include/pins.h` and fails if a GPIO here disagrees with the firmware.
 *
 * Conventions: the logic side is drawn in ink, the 12 V firing loop in the accent
 * colour. Power is shown with flags (+5V, +3V3) and ground symbols, as on a real
 * schematic, so only signals are drawn as wires. The firing loop shares no copper
 * with the logic: the relay contact, the opto-isolator and the second pole of the
 * key are the only links, and all three are drawn crossing the gap.
 */

export interface Pin {
  /** Net id, shared by the table row and the drawn wire. */
  net: string;
  /** Macro in firmware/include/pins.h. */
  define: string;
  gpio: number;
  signal: string;
  to: string;
  note: string;
}

export const PINS: readonly Pin[] = [
  { net: 'dout', define: 'HF_PIN_HX711_DOUT', gpio: 16, signal: 'Load cell data', to: 'U2 HX711 · DT', note: 'Low when a conversion is ready (80 SPS: RATE pin high).' },
  { net: 'hxsck', define: 'HF_PIN_HX711_SCK', gpio: 17, signal: 'Load cell clock', to: 'U2 HX711 · SCK', note: '25 pulses per read selects channel A, gain 128. Held high > 60 µs powers it down.' },
  { net: 'tcsck', define: 'HF_PIN_TC_SCK', gpio: 18, signal: 'Thermocouple clock', to: 'U3 MAX31855 · SCK', note: 'VSPI, 4 MHz, mode 0.' },
  { net: 'miso', define: 'HF_PIN_TC_MISO', gpio: 19, signal: 'Thermocouple data', to: 'U3 MAX31855 · SO', note: '32-bit frame with open, short-to-GND and short-to-VCC fault bits.' },
  { net: 'cs', define: 'HF_PIN_TC_CS', gpio: 4, signal: 'Thermocouple select', to: 'U3 MAX31855 · CS', note: 'Low starts a read; 10 reads a second is plenty for a case temperature.' },
  { net: 'key', define: 'HF_PIN_KEY', gpio: 32, signal: 'Arm key sense', to: 'SW1b to GND', note: 'Internal pull-up. The key’s other pole breaks the firing loop itself.' },
  { net: 'relay', define: 'HF_PIN_RELAY', gpio: 26, signal: 'Relay drive', to: 'R2 → Q1 gate', note: 'Logic-level MOSFET; R3 holds the gate low through reset and boot.' },
  { net: 'cont', define: 'HF_PIN_CONTINUITY', gpio: 33, signal: 'Igniter continuity', to: 'U4 opto · collector', note: 'Internal pull-up; the opto pulls it low while about 2 mA flows through the igniter.' },
  { net: 'lamp', define: 'HF_PIN_ARMED_LAMP', gpio: 27, signal: 'Armed lamp', to: 'R4 → D2 → GND', note: 'Lit in ARMED, COUNTDOWN and FIRING.' },
];

export interface Part {
  ref: string;
  part: string;
  spec: string;
  qty: number;
  why: string;
}

/** Bill of materials. Specs are what the firmware and the numbers on this page assume. */
export const BOM: readonly Part[] = [
  { ref: 'U1', part: 'ESP32-DevKitC (WROOM-32)', spec: 'USB to laptop, 921 600 baud', qty: 1, why: 'Runs the 1 kHz loop and the interlock; powered from the laptop, so the logic shares no ground with the firing battery.' },
  { ref: 'U2', part: 'HX711 load-cell amplifier with separate VCC / VDD', spec: 'VCC 5 V, VDD 3.3 V, RATE high (80 SPS)', qty: 1, why: '24-bit bridge ADC. The VDD pin keeps its logic at 3.3 V for the ESP32.' },
  { ref: 'LC1', part: 'S-beam load cell', spec: '100 kg, 2 mV/V, M12 both ends', qty: 1, why: 'About 7× the H-class peak, which leaves room for a pressure spike and for bigger motors. See the sizing calculator.' },
  { ref: 'U3', part: 'MAX31855K breakout', spec: '3.3 V, type K, 0.25 °C steps', qty: 1, why: 'Cold-junction compensated thermocouple reader with fault detection.' },
  { ref: 'TC1', part: 'Type K thermocouple, exposed tip', spec: '−50 to 400 °C, glass-fibre lead', qty: 1, why: 'Hose-clamped to the motor case to see how hot the casing gets.' },
  { ref: 'K1', part: 'Relay, 5 V coil', spec: 'Contact rated ≥ 10 A at 30 V DC', qty: 1, why: 'The only thing that closes the firing loop. Its contact is isolated from the coil.' },
  { ref: 'Q1', part: 'N-channel logic-level MOSFET', spec: 'e.g. IRLZ44N or AO3400, V_GS(th) < 2 V', qty: 1, why: 'Switches the relay coil from a 3.3 V pin.' },
  { ref: 'D1', part: 'Flyback diode 1N4007', spec: 'Across K1 coil', qty: 1, why: 'Catches the coil’s turn-off spike before it reaches Q1.' },
  { ref: 'R2, R3', part: 'Resistors', spec: '100 Ω gate, 100 kΩ gate pull-down', qty: 2, why: 'R3 keeps the relay off while the ESP32 boots and its pins float.' },
  { ref: 'SW1', part: 'Two-pole key switch', spec: 'Key removable only in OFF', qty: 1, why: 'One pole breaks the firing loop in hardware, the other tells the firmware. The key lives in the range officer’s pocket.' },
  { ref: 'U4', part: 'Opto-isolator PC817', spec: 'CTR ≥ 50 %', qty: 1, why: 'Senses igniter continuity across the isolation gap.' },
  { ref: 'R1', part: 'Resistor 4.7 kΩ, 1/2 W', spec: 'Continuity sense current ≈ 2.3 mA', qty: 1, why: 'Far below the no-fire current of common e-matches; check your igniter’s data sheet.' },
  { ref: 'F1', part: 'Blade fuse and holder', spec: '10 A', qty: 1, why: 'A shorted lead blows the fuse rather than the battery wiring.' },
  { ref: 'BT1', part: '12 V battery', spec: 'Small sealed lead-acid or 3S LiPo with a disconnect', qty: 1, why: 'Firing power only. Disconnect it to make the stand safe.' },
  { ref: 'D2, R4', part: 'Panel LED and 330 Ω resistor', spec: 'Amber, 5 mm', qty: 1, why: 'ARMED lamp visible from the firing line.' },
  { ref: 'J1', part: 'Igniter clips on 15 m twin lead', spec: '≥ 1.0 mm² (18 AWG)', qty: 1, why: 'Long enough to put the firing box at the personnel distance.' },
];

// ------------------------------------------------------------------ drawing

const W = 1180;
const H = 770;

type Pt = [number, number];
const path = (pts: Pt[]) => 'M' + pts.map(([x, y]) => `${x} ${y}`).join(' L');
const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;');

function text(x: number, y: number, s: string, cls = 'wt', anchor: 'start' | 'middle' | 'end' = 'start'): string {
  return `<text x="${x}" y="${y}" class="${cls}" text-anchor="${anchor}">${esc(s)}</text>`;
}
function wire(pts: Pt[], cls = 'ww'): string {
  return `<path d="${path(pts)}" class="${cls}"/>`;
}
function dot(x: number, y: number, cls = 'wd'): string {
  return `<circle cx="${x}" cy="${y}" r="3.2" class="${cls}"/>`;
}
function ground(x: number, y: number, cls = 'ww'): string {
  return `<path d="M${x} ${y} v8 M${x - 9} ${y + 8} h18 M${x - 5.5} ${y + 12} h11 M${x - 2} ${y + 16} h4" class="${cls}"/>`;
}
/** Power flag pointing up from (x, y). */
function flag(x: number, y: number, label: string): string {
  return `<path d="M${x} ${y} v-14 M${x - 8} ${y - 14} h16" class="ww"/>` + text(x, y - 20, label, 'wt wp', 'middle');
}
function block(x: number, y: number, w: number, h: number, ref: string, name: string, sub = '', inside = false): string {
  const ty = inside ? y + 20 : y - 9;
  return (
    `<rect x="${x}" y="${y}" width="${w}" height="${h}" class="wb"/>` +
    text(x + (inside ? 10 : 0), ty, ref, 'wt wref') +
    text(x + (inside ? 10 : 0) + ref.length * 8 + 8, ty, name, 'wt wname') +
    (sub ? (inside ? text(x + 10, y + 36, sub, 'wt wsub') : text(x + w / 2, y + h / 2 + 4, sub, 'wt wsub', 'middle')) : '')
  );
}
/** IEC resistor (box) between two points on a horizontal or vertical line. */
function resistor(x1: number, y1: number, x2: number, y2: number, ref: string, value: string, cls = 'ww', labelSide: 1 | -1 = -1): string {
  const horiz = y1 === y2;
  const len = horiz ? x2 - x1 : y2 - y1;
  const body = 34;
  const a = (len - body) / 2;
  if (horiz) {
    const lx = (x1 + x2) / 2;
    return (
      wire([[x1, y1], [x1 + a, y1]], cls) +
      `<rect x="${x1 + a}" y="${y1 - 6}" width="${body}" height="12" class="${cls} wfill"/>` +
      wire([[x1 + a + body, y1], [x2, y2]], cls) +
      text(lx, y1 + (labelSide < 0 ? -12 : 22), `${ref} ${value}`, 'wt wsub', 'middle')
    );
  }
  return (
    wire([[x1, y1], [x1, y1 + a]], cls) +
    `<rect x="${x1 - 6}" y="${y1 + a}" width="12" height="${body}" class="${cls} wfill"/>` +
    wire([[x1, y1 + a + body], [x2, y2]], cls) +
    text(x1 + (labelSide > 0 ? 12 : -12), y1 + len / 2 + 4, `${ref} ${value}`, 'wt wsub', labelSide > 0 ? 'start' : 'end')
  );
}
/** Normally-open contact on a horizontal line from x1 to x2 (blade lifted). */
function contact(x1: number, x2: number, y: number, cls: string): string {
  return `<circle cx="${x1}" cy="${y}" r="2.6" class="${cls} wfill"/><circle cx="${x2}" cy="${y}" r="2.6" class="${cls} wfill"/><path d="M${x1 + 2} ${y - 1} L${x2 - 2} ${y - 14}" class="${cls}"/>`;
}
/** Diode on a vertical line, cathode at the top (pointing up). */
function diodeUp(x: number, y1: number, y2: number, cls = 'ww'): string {
  const m = (y1 + y2) / 2;
  return wire([[x, y1], [x, m - 7]], cls) + `<path d="M${x - 8} ${m - 7} h16 M${x} ${m - 7} L${x - 8} ${m + 7} h16 Z" class="${cls} wfill"/>` + wire([[x, m + 7], [x, y2]], cls);
}
/** LED on a horizontal line pointing right (anode left). */
function ledRight(x1: number, x2: number, y: number, cls = 'ww'): string {
  const m = (x1 + x2) / 2;
  return (
    wire([[x1, y], [m - 7, y]], cls) +
    `<path d="M${m - 7} ${y - 8} v16 L${m + 7} ${y} Z M${m + 7} ${y - 8} v16" class="${cls} wfill"/>` +
    `<path d="M${m + 1} ${y - 11} l6 -7 m-4 0 h4 v4 M${m + 7} ${y - 9} l6 -7 m-4 0 h4 v4" class="${cls} wthin"/>` +
    wire([[m + 7, y], [x2, y]], cls)
  );
}

/** Net group: everything inside lights up together. */
const net = (id: string, body: string) => `<g class="net" data-net="${id}">${body}</g>`;

export interface DrawOptions {
  /** Inline a stylesheet so the SVG stands on its own (README, docs). */
  standalone?: 'dark' | 'light';
  title?: string;
}

const PALETTE = {
  dark: { bg: '#12100e', ink: '#ece5da', muted: '#8b8278', faint: '#4a443e', fire: '#ff6b1a', panel: '#151210' },
  light: { bg: '#f9f6ef', ink: '#1d1a16', muted: '#6f665b', faint: '#c9bfae', fire: '#c9430c', panel: '#f5f0e7' },
};

/** Stylesheet for the drawing. The page version reads the console's CSS variables. */
export function wiringCss(p?: (typeof PALETTE)['dark']): string {
  const v = (name: string, fallback: string) => (p ? fallback : `var(--${name})`);
  const ink = v('text', p?.ink ?? '');
  const muted = v('muted', p?.muted ?? '');
  const faint = v('faint', p?.faint ?? '');
  const fire = v('accent', p?.fire ?? '');
  const panel = v('panel', p?.panel ?? '');
  return `
.ww{fill:none;stroke:${ink};stroke-width:1.4;stroke-linejoin:round;stroke-linecap:round}
.wf{fill:none;stroke:${fire};stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
.wthin{stroke-width:1.1}
.wfill{fill:${panel}}
.wb{fill:${panel};stroke:${ink};stroke-width:1.4}
.wd{fill:${ink}}
.wdf{fill:${fire}}
.wmech{fill:none;stroke:${muted};stroke-width:1.2;stroke-dasharray:5 4}
.wgrid{fill:none;stroke:${faint};stroke-width:1}
.wt{font:500 12px 'IBM Plex Mono',ui-monospace,Menlo,monospace;fill:${ink}}
.wref{font-weight:600}
.wname{font-family:Inter,'Helvetica Neue',Arial,sans-serif;font-weight:600;font-size:13px}
.wsub,.wpin,.wnet{fill:${muted};font-size:11px}
.wp{font-size:11px;font-weight:600}
.wfire{fill:${fire}}
.wtitle{font:600 11px 'IBM Plex Mono',ui-monospace,monospace;letter-spacing:.14em;fill:${muted}}
`;
}

/** The schematic as an SVG string (no DOM needed, so Node can export it). */
export function wiringSvg(opts: DrawOptions = {}): string {
  const o: string[] = [];
  const p = opts.standalone ? PALETTE[opts.standalone] : undefined;

  // Frame and title block, drawing-set style.
  o.push(`<rect x="8" y="8" width="${W - 16}" height="${H - 16}" class="wgrid"/>`);
  o.push(text(24, H - 20, 'HOTFIRE · STAND WIRING · SHEET 1/1', 'wtitle'));
  o.push(text(W - 24, H - 20, 'LOGIC: USB 5 V   FIRING: 12 V, ISOLATED', 'wtitle', 'end'));

  // ---- U1 ESP32
  const ux = 90;
  const ur = 240;
  o.push(block(ux, 50, ur - ux, 670, 'U1', 'ESP32', 'DevKitC', true));
  o.push(wire([[ux, 110], [ux - 22, 110]]) + text(ux - 26, 114, 'USB', 'wt wp', 'end'));
  o.push(text(ux - 26, 126, 'laptop', 'wt wsub', 'end'));
  o.push(wire([[ux, 170], [ux - 30, 170]]) + text(ux + 8, 174, '5V', 'wt wpin') + flag(ux - 30, 170, '+5V'));
  o.push(wire([[ux, 210], [ux - 30, 210]]) + text(ux + 8, 214, '3V3', 'wt wpin') + flag(ux - 30, 210, '+3V3'));
  o.push(wire([[ux, 250], [ux - 30, 250]]) + text(ux + 8, 254, 'GND', 'wt wpin') + ground(ux - 30, 250));

  const pinY: Record<string, number> = { dout: 100, hxsck: 130, tcsck: 300, miso: 330, cs: 360, key: 430, relay: 600, cont: 645, lamp: 700 };
  for (const pin of PINS) {
    const y = pinY[pin.net];
    o.push(net(pin.net, text(ur - 8, y + 4, `IO${pin.gpio}`, 'wt wpin', 'end') + wire([[ur, y], [ur + 20, y]]) + dot(ur + 20, y)));
  }

  // ---- U2 HX711 + LC1
  const hx = 440;
  const hw = 190;
  o.push(block(hx, 70, hw, 110, 'U2', 'HX711', 'gain 128 · 80 SPS'));
  o.push(wire([[hx + 120, 70], [hx + 120, 50]]) + flag(hx + 120, 50, '+5V'));
  o.push(wire([[hx + 160, 70], [hx + 160, 50]]) + flag(hx + 160, 50, '+3V3'));
  o.push(text(hx + 120, 84, 'VCC', 'wt wpin', 'middle') + text(hx + 160, 84, 'VDD', 'wt wpin', 'middle'));
  o.push(wire([[hx + 40, 180], [hx + 40, 192]]) + ground(hx + 40, 192) + text(hx + 40, 174, 'GND', 'wt wpin', 'middle'));
  o.push(net('dout', wire([[ur + 20, 100], [hx, 100]]) + text(330, 94, 'DOUT', 'wt wnet', 'middle') + text(hx + 8, 104, 'DT', 'wt wpin')));
  o.push(net('hxsck', wire([[ur + 20, 130], [hx, 130]]) + text(330, 124, 'SCK', 'wt wnet', 'middle') + text(hx + 8, 134, 'SCK', 'wt wpin')));
  const lc = 730;
  const bridge = [
    ['E+', 'red', 100],
    ['A+', 'green', 122],
    ['A−', 'white', 144],
    ['E−', 'black', 166],
  ] as const;
  o.push(block(lc, 70, 170, 110, 'LC1', 'Load cell', ''));
  o.push(text(lc + 12, 100, '100 kg', 'wt wsub') + text(lc + 12, 116, 'S-beam', 'wt wsub') + text(lc + 12, 132, '2 mV/V', 'wt wsub'));
  for (const [pin, colour, y] of bridge) {
    o.push(text(hx + hw - 8, y + 4, pin, 'wt wpin', 'end') + wire([[hx + hw, y], [lc, y]]) + text(hx + hw + (lc - hx - hw) / 2, y - 4, colour, 'wt wnet', 'middle'));
  }
  // Wheatstone bridge glyph inside LC1.
  const bx = lc + 125;
  const by = 125;
  o.push(`<path d="M${bx} ${by - 28} L${bx + 24} ${by} L${bx} ${by + 28} L${bx - 24} ${by} Z" class="ww wthin"/>`);
  o.push(`<path d="M${bx - 12} ${by + 10} l24 -24 m-5 0 h5 v5" class="ww wthin"/>`);

  // ---- U3 MAX31855 + TC1
  const mx = 440;
  o.push(block(mx, 270, hw, 120, 'U3', 'MAX31855'));
  o.push(wire([[mx + 150, 270], [mx + 150, 250]]) + flag(mx + 150, 250, '+3V3') + text(mx + 150, 284, 'VIN', 'wt wpin', 'middle'));
  o.push(wire([[mx + 40, 390], [mx + 40, 400]]) + ground(mx + 40, 400) + text(mx + 40, 384, 'GND', 'wt wpin', 'middle'));
  const spi: [string, number, string, string][] = [
    ['tcsck', 300, 'SCK', 'SCK'],
    ['miso', 330, 'MISO', 'SO'],
    ['cs', 360, 'CS', 'CS'],
  ];
  for (const [id, y, label, pinName] of spi) {
    o.push(net(id, wire([[ur + 20, y], [mx, y]]) + text(330, y - 6, label, 'wt wnet', 'middle') + text(mx + 8, y + 4, pinName, 'wt wpin')));
  }
  o.push(text(mx + hw - 8, 314, 'T+', 'wt wpin', 'end') + text(mx + hw - 8, 344, 'T−', 'wt wpin', 'end'));
  o.push(wire([[mx + hw, 310], [720, 310], [770, 325]]) + wire([[mx + hw, 340], [720, 340], [770, 325]]) + dot(770, 325));
  o.push(text(676, 304, 'yellow', 'wt wnet', 'middle') + text(676, 356, 'red', 'wt wnet', 'middle'));
  o.push(text(784, 322, 'TC1', 'wt wref') + text(784, 338, 'type K, clamped to the case', 'wt wsub'));

  // ---- Key, second pole (logic side)
  const kx = 880;
  o.push(net('key', wire([[ur + 20, 430], [kx, 430]]) + text(330, 424, 'KEY', 'wt wnet', 'middle') + contact(kx, kx + 50, 430, 'ww') + wire([[kx + 50, 430], [kx + 80, 430], [kx + 80, 438]]) + ground(kx + 80, 438)));
  o.push(text(kx - 4, 414, 'SW1b', 'wt wref', 'end'));

  // ---- Relay driver (logic side)
  const cx = 540;
  o.push(flag(cx, 486, '+5V'));
  o.push(wire([[cx, 486], [cx, 498]]));
  o.push(`<rect x="${cx - 12}" y="498" width="24" height="42" class="ww wfill"/>`);
  o.push(`<path d="M${cx - 12} 540 L${cx + 12} 498" class="ww wthin"/>`);
  o.push(text(cx - 20, 516, 'K1', 'wt wref', 'end') + text(cx - 20, 532, 'coil', 'wt wsub', 'end'));
  o.push(wire([[cx, 492], [cx + 44, 492]]) + diodeUp(cx + 44, 492, 548) + wire([[cx + 44, 548], [cx, 548]]) + dot(cx, 492) + dot(cx, 548));
  o.push(text(cx + 56, 524, 'D1', 'wt wref'));
  o.push(wire([[cx, 540], [cx, 576]]));
  // Q1: simplified enhancement N-MOSFET.
  o.push(`<path d="M${cx} 576 h-14 M${cx - 14} 584 v32 M${cx} 624 h-14 M${cx} 600 h-14 M${cx - 20} 584 v32" class="ww"/>`);
  o.push(`<path d="M${cx - 13} 600 l7 -4 v8 Z" class="ww wfill"/>`);
  o.push(wire([[cx, 624], [cx, 660]]) + ground(cx, 660));
  o.push(text(cx + 10, 596, 'Q1', 'wt wref') + text(cx + 10, 612, 'N-MOSFET', 'wt wsub'));
  o.push(
    net(
      'relay',
      wire([[ur + 20, 600], [340, 600]]) +
        text(300, 594, 'RELAY', 'wt wnet', 'middle') +
        resistor(340, 600, 420, 600, 'R2', '100Ω') +
        wire([[420, 600], [cx - 20, 600]]) +
        dot(470, 600),
    ),
  );
  o.push(resistor(470, 600, 470, 660, 'R3', '100k', 'ww', -1) + ground(470, 660));
  // Mechanical link: coil to contact, crossing the isolation gap.
  o.push(`<path d="M${cx + 12} 506 L${cx + 80} 506 L${cx + 80} 468 L795 468 L795 506" class="wmech"/>`);

  // ---- Opto output (logic side) and armed lamp
  o.push(net('cont', wire([[ur + 20, 645], [330, 645]]) + text(300, 639, 'CONT', 'wt wnet', 'middle') + `<path d="M330 645 l10 -8 h40 v16 h-40 Z" class="ww wfill"/>` + text(360, 649, 'U4', 'wt wpin', 'middle')));
  o.push(net('lamp', wire([[ur + 20, 700], [300, 700]]) + text(330 - 40, 694, 'LAMP', 'wt wnet', 'middle') + resistor(300, 700, 370, 700, 'R4', '330Ω', 'ww', 1) + ledRight(370, 420, 700) + wire([[420, 700], [430, 700], [430, 706]]) + ground(430, 706)));
  o.push(text(395, 724, 'D2', 'wt wref', 'middle'));

  // ---- Firing loop (12 V, isolated)
  const top = 520;
  const bot = 700;
  const bt = 1110;
  const ig = 700;
  const n1 = 990;
  const f = 'wf';
  o.push(wire([[ig, top], [770, top]], f));
  o.push(contact(770, 820, top, f));
  o.push(text(795, top + 22, 'K1', 'wt wref wfire', 'middle'));
  o.push(wire([[820, top], [kx, top]], f));
  o.push(contact(kx, kx + 50, top, f));
  o.push(text(kx + 25, top + 22, 'SW1a', 'wt wref wfire', 'middle'));
  o.push(wire([[kx + 50, top], [1030, top]], f));
  o.push(`<rect x="1030" y="${top - 7}" width="40" height="14" class="${f} wfill"/><path d="M1030 ${top} h40" class="${f} wthin"/>`);
  o.push(text(1050, top - 14, 'F1 10A', 'wt wsub', 'middle'));
  o.push(wire([[1070, top], [bt, top], [bt, 590]], f));
  // Battery BT1, + at the top.
  o.push(`<path d="M${bt - 18} 590 h36 M${bt - 10} 600 h20 M${bt - 18} 610 h36 M${bt - 10} 620 h20" class="${f}"/>`);
  o.push(wire([[bt, 620], [bt, bot], [ig, bot]], f));
  o.push(text(bt + 26, 596, '+', 'wt wfire') + text(bt + 26, 612, 'BT1', 'wt wref wfire') + text(bt + 26, 628, '12 V', 'wt wsub'));
  // Igniter E1 between the rail and the bottom return.
  o.push(wire([[ig, top], [ig, 600]], f));
  o.push(`<path d="M${ig} 600 l-9 5 l18 8 l-18 8 l18 8 l-9 5" class="${f}"/>`);
  o.push(wire([[ig, 634], [ig, bot]], f));
  o.push(text(ig - 16, 612, 'E1', 'wt wref wfire', 'end') + text(ig - 16, 628, 'igniter', 'wt wsub', 'end'));
  o.push(text(ig - 16, 644, 'J1 clips', 'wt wsub', 'end'));
  // Continuity sense branch: N1 → R1 → opto LED → N2, bypassing SW1a and K1.
  const sy = 575;
  o.push(dot(n1, top, 'wdf') + wire([[n1, top], [n1, sy]], f));
  o.push(resistor(920, sy, n1, sy, 'R1', '4.7k', f, 1));
  o.push(wire([[920, sy], [905, sy]], f));
  // Opto LED pointing left, phototransistor beneath, in one package.
  o.push(`<rect x="826" y="${sy - 22}" width="86" height="88" class="ww wfill" stroke-dasharray="3 3"/>`);
  o.push(`<path d="M890 ${sy - 8} v16 L876 ${sy} Z M876 ${sy - 8} v16" class="${f} wfill"/>`);
  o.push(wire([[905, sy], [890, sy]], f) + wire([[876, sy], [ig, sy]], f) + dot(ig, sy, 'wdf'));
  o.push(`<path d="M878 ${sy + 12} l-6 10 m0 -4 v4 h4 M888 ${sy + 12} l-6 10 m0 -4 v4 h4" class="ww wthin"/>`);
  // Phototransistor: collector to the CONT label, emitter to ground.
  o.push(`<path d="M856 ${sy + 30} v26 M856 ${sy + 36} L842 ${sy + 28} M856 ${sy + 50} L842 ${sy + 58}" class="ww"/>`);
  o.push(net('cont', wire([[842, sy + 28], [830, sy + 28]]) + `<path d="M830 ${sy + 28} l-10 -8 h-40 v16 h40 Z" class="ww wfill"/>` + text(800, sy + 32, 'CONT', 'wt wpin', 'middle')));
  o.push(wire([[842, sy + 58], [842, sy + 74]]) + ground(842, sy + 74));
  o.push(text(918, sy + 60, 'U4', 'wt wref') + text(918, sy + 74, 'PC817', 'wt wsub'));
  // Key: mechanical link between the two poles.
  o.push(`<path d="M${kx + 25} 424 L${kx + 25} 512" class="wmech"/>`);
  o.push(text(kx + 60, 476, 'SW1 arm key, two poles', 'wt wsub'));
  o.push(text(ig + 14, bot - 10, 'FIRING LOOP · 12 V · NO COMMON GROUND WITH LOGIC', 'wt wsub wfire'));

  const style = `<style>${wiringCss(p)}</style>`;
  const bg = p ? `<rect width="${W}" height="${H}" fill="${p.bg}"/>` : '';
  const title = opts.title ?? 'Hotfire stand wiring: ESP32, HX711 load cell, MAX31855 thermocouple, relay-driven 12 V firing loop with key switch and opto-isolated continuity sense';
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" role="img" aria-labelledby="wiring-title"><title id="wiring-title">${esc(title)}</title>${style}${bg}${o.join('')}</svg>`;
}

/** Parse `#define HF_PIN_X n` lines from the firmware's pin header. */
export function parsePinsHeader(src: string): Map<string, number> {
  const out = new Map<string, number>();
  for (const m of src.matchAll(/^#define\s+(HF_PIN_\w+)\s+(\d+)/gm)) out.set(m[1], Number(m[2]));
  return out;
}

// Strip chart: thrust (left axis) and case temperature (right axis) over the last
// 20 s. Calm by design: the time axis glides on a display clock instead of jumping
// with each batch of samples, and both axes ease to new ranges instead of snapping.

import type { Telemetry } from './telemetry';

const WINDOW_S = 20;

interface Palette {
  bg: string;
  grid: string;
  frame: string;
  text: string;
  muted: string;
  accent: string;
  accentFill: string;
  burnFill: string;
  temp: string;
}

function readPalette(el: HTMLElement): Palette {
  const cs = getComputedStyle(el);
  const v = (n: string) => cs.getPropertyValue(n).trim();
  return {
    bg: v('--panel'),
    grid: v('--grid'),
    frame: v('--line'),
    text: v('--text'),
    muted: v('--muted'),
    accent: v('--accent'),
    accentFill: v('--accent-fill'),
    burnFill: v('--burn-fill'),
    temp: v('--temp'),
  };
}

/** Smallest "nice" number (1, 2, 2.5, 5 × 10^k) at or above x. */
export function niceCeil(x: number): number {
  const p = 10 ** Math.floor(Math.log10(x));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= x - 1e-9) return m * p;
  return 10 * p;
}

export class StripChart {
  private ctx: CanvasRenderingContext2D;
  private pal: Palette;
  private w = 0;
  private h = 0;
  private displayT: number | null = null;
  private lastWall = 0;
  private yMax = 50;
  private tMax = 100;
  private reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;

  constructor(
    private readonly canvas: HTMLCanvasElement,
    private readonly tel: Telemetry,
  ) {
    this.ctx = canvas.getContext('2d')!;
    this.pal = readPalette(canvas);
    new ResizeObserver(() => this.resize()).observe(canvas);
    this.resize();
  }

  restyle(): void {
    this.pal = readPalette(this.canvas);
  }

  private resize(): void {
    const r = this.canvas.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    this.w = r.width;
    this.h = r.height;
    this.canvas.width = Math.round(r.width * dpr);
    this.canvas.height = Math.round(r.height * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  /** Advance the display clock: glide at wall-clock rate, ease toward the data. */
  private clock(wall: number): number {
    const tel = this.tel;
    const dt = this.lastWall ? Math.min((wall - this.lastWall) / 1000, 0.1) : 0;
    this.lastWall = wall;
    if (this.displayT === null || Math.abs(tel.lastT - this.displayT) > 1.5) {
      this.displayT = tel.lastT;
    } else {
      this.displayT += dt;
      // Run a little behind the newest sample so the line never outruns the data.
      const target = tel.lastT - 0.04;
      this.displayT += (target - this.displayT) * Math.min(1, dt * 4);
    }
    return this.displayT;
  }

  private ease(cur: number, target: number, wall: number): number {
    if (this.reduced) return target;
    void wall;
    return cur + (target - cur) * 0.08;
  }

  draw(wall: number): void {
    const { ctx, w, h, pal, tel } = this;
    if (!w || !h) return;
    const ring = tel.ring;
    const now = this.clock(wall);
    const t0 = now - WINDOW_S;
    const compact = w < 520;
    const padL = compact ? 34 : 46;
    const padR = compact ? 34 : 46;
    const padT = 24;
    const padB = 26;
    const pw = w - padL - padR;
    const ph = h - padT - padB;

    // Visible extremes for the axis targets.
    let fMax = 0;
    let tcMax = 0;
    for (let k = ring.size - 1; k >= 0; k--) {
      const i = ring.at(k);
      if (ring.t[i] < t0 - 1) break;
      fMax = Math.max(fMax, ring.thrust[i]);
      if (Number.isFinite(ring.temp[i])) tcMax = Math.max(tcMax, ring.temp[i]);
    }
    this.yMax = this.ease(this.yMax, niceCeil(Math.max(50, fMax * 1.15)), wall);
    this.tMax = this.ease(this.tMax, niceCeil(Math.max(100, tcMax * 1.25)), wall);
    const x = (t: number) => padL + ((t - t0) / WINDOW_S) * pw;
    const yF = (f: number) => padT + ph - (Math.max(-0.05 * this.yMax, f) / this.yMax) * ph;
    const yT = (c: number) => padT + ph - (c / this.tMax) * ph;

    ctx.clearRect(0, 0, w, h);
    ctx.font = `${compact ? 10 : 11}px "IBM Plex Mono", ui-monospace, monospace`;
    ctx.textBaseline = 'middle';

    // Horizontal grid on the thrust axis, with temperature labels on the right.
    const step = niceCeil(this.yMax / 5);
    ctx.lineWidth = 1;
    for (let f = 0; f <= this.yMax + 1e-6; f += step) {
      const y = Math.round(yF(f)) + 0.5;
      ctx.strokeStyle = f === 0 ? pal.frame : pal.grid;
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(padL + pw, y);
      ctx.stroke();
      ctx.fillStyle = pal.muted;
      ctx.textAlign = 'right';
      ctx.fillText(f.toFixed(0), padL - 8, y);
    }
    // The temperature axis keeps its own round ticks.
    const tStep = niceCeil(this.tMax / 4);
    ctx.fillStyle = pal.temp;
    ctx.textAlign = 'left';
    for (let c = 0; c <= this.tMax + 1e-6; c += tStep) {
      ctx.fillText(c.toFixed(0), padL + pw + 8, Math.round(yT(c)) + 0.5);
    }

    // Vertical grid every 5 s of board time, labelled relative to the relay or as mm:ss.
    ctx.textAlign = 'center';
    // After a fire the grid is pinned to the relay closing (T+5, T+10 …) and scrolls with
    // the data; before one it is pinned to "now" and stays still while the data moves.
    const base = tel.fireT ?? now;
    for (let s = base + Math.ceil((t0 - base) / 5 - 1e-9) * 5; s <= now + 1e-9; s += 5) {
      const xx = Math.round(x(s)) + 0.5;
      ctx.strokeStyle = pal.grid;
      ctx.beginPath();
      ctx.moveTo(xx, padT);
      ctx.lineTo(xx, padT + ph);
      ctx.stroke();
      ctx.fillStyle = pal.muted;
      ctx.fillText(timeLabel(s, tel.fireT, now), xx, h - padB / 2 + 2);
    }

    ctx.save();
    ctx.beginPath();
    ctx.rect(padL, padT - 2, pw, ph + 4);
    ctx.clip();

    // Burn window (from the reduction) or the live burn so far.
    const rep = tel.report;
    if (rep && rep.tEnd > t0) {
      ctx.fillStyle = pal.burnFill;
      ctx.fillRect(x(rep.tStart), padT, x(rep.tEnd) - x(rep.tStart), ph);
    }
    if (tel.fireT !== null && tel.fireT > t0) {
      const xx = Math.round(x(tel.fireT)) + 0.5;
      ctx.strokeStyle = pal.accent;
      ctx.setLineDash([3, 4]);
      ctx.beginPath();
      ctx.moveTo(xx, padT);
      ctx.lineTo(xx, padT + ph);
      ctx.stroke();
      ctx.setLineDash([]);
    }

    // Temperature trace.
    ctx.strokeStyle = pal.temp;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    let pen = false;
    for (let k = 0; k < ring.size; k++) {
      const i = ring.at(k);
      if (ring.t[i] < t0 - 0.2) continue;
      const c = ring.temp[i];
      if (!Number.isFinite(c)) {
        pen = false;
        continue;
      }
      if (pen) ctx.lineTo(x(ring.t[i]), yT(c));
      else ctx.moveTo(x(ring.t[i]), yT(c));
      pen = true;
    }
    ctx.stroke();

    // Thrust trace with a soft fill underneath.
    ctx.beginPath();
    let first = -1;
    let lastX = 0;
    for (let k = 0; k < ring.size; k++) {
      const i = ring.at(k);
      if (ring.t[i] < t0 - 0.2) continue;
      const xx = x(ring.t[i]);
      if (first < 0) {
        ctx.moveTo(xx, yF(ring.thrust[i]));
        first = xx;
      } else ctx.lineTo(xx, yF(ring.thrust[i]));
      lastX = xx;
    }
    if (first >= 0) {
      ctx.strokeStyle = pal.accent;
      ctx.lineWidth = 2;
      ctx.lineJoin = 'round';
      ctx.stroke();
      ctx.lineTo(lastX, yF(0));
      ctx.lineTo(first, yF(0));
      ctx.closePath();
      ctx.fillStyle = pal.accentFill;
      ctx.fill();
    }
    ctx.restore();

    // Axis captions.
    ctx.fillStyle = pal.muted;
    ctx.textAlign = 'left';
    ctx.fillText('N', padL - 8 - ctx.measureText('N').width, 8);
    ctx.textAlign = 'left';
    ctx.fillStyle = pal.temp;
    ctx.fillText('°C', padL + pw + 8, 8);
  }
}

function timeLabel(s: number, fireT: number | null, now: number): string {
  if (fireT !== null) {
    const d = Math.round(s - fireT);
    return d === 0 ? 'T' : `T${d > 0 ? '+' : '−'}${Math.abs(d)} s`;
  }
  const d = Math.round(s - now);
  return d === 0 ? 'now' : `−${Math.abs(d)} s`;
}

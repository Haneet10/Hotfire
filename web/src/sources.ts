// Where the bytes come from. Each source delivers the board's raw serial stream and
// carries host frames back; the dashboard decodes all three the same way.
//
//   SimSource     the stand simulated in this tab (src/stand.ts)
//   BridgeSource  `hotfire serve` over WebSocket: a real board, or its --sim stand
//   SerialSource  a board on USB through Web Serial (Chrome, Edge)

import { Bench, BenchError, type BenchView } from './stand';
import { State } from './interlock';

export type Kind = 'sim' | 'bridge' | 'serial';

/** Physical actions a simulated bench accepts (locally or through the bridge). */
export interface BenchHands {
  setKey(on: boolean): Promise<void>;
  setIgniter(on: boolean): Promise<void>;
  setThermocouple(plugged: boolean): Promise<void>;
  reload(): Promise<void>;
  view(): BenchView | null;
}

export interface SourceEvents {
  bytes(b: Uint8Array): void;
  status(text: string, ok: boolean): void;
  control?(inControl: boolean, note: string): void;
  notice?(text: string): void;
}

export interface Source {
  readonly kind: Kind;
  readonly label: string;
  readonly hands: BenchHands | null;
  canCommand(): boolean;
  start(on: SourceEvents): Promise<void>;
  send(frame: Uint8Array): void;
  stop(): void;
}

export class SimSource implements Source {
  readonly kind = 'sim';
  readonly label = 'simulated stand';
  readonly bench = new Bench(Math.floor(Math.random() * 2 ** 31));
  private timer = 0;
  private t0 = 0;
  readonly hands: BenchHands;

  constructor() {
    const b = this.bench;
    const wrap = (fn: () => void) => async () => fn();
    this.hands = {
      setKey: (on) => wrap(() => b.setKey(on))(),
      setIgniter: (on) => wrap(() => b.setIgniter(on))(),
      setThermocouple: (p) => wrap(() => b.setThermocouple(p))(),
      reload: wrap(() => b.reload()),
      view: () => b.view(),
    };
  }

  canCommand(): boolean {
    return true;
  }

  async start(on: SourceEvents): Promise<void> {
    this.t0 = performance.now();
    on.status('simulated · in this tab', true);
    on.control?.(true, 'you have control');
    const pump = () => on.bytes(this.bench.advance(Math.floor(performance.now() - this.t0)));
    pump();
    this.timer = window.setInterval(pump, 20);
  }

  send(frame: Uint8Array): void {
    this.bench.advance(Math.floor(performance.now() - this.t0));
    this.bench.receive(frame);
  }

  stop(): void {
    clearInterval(this.timer);
  }
}

interface BridgeStatus {
  type: 'status';
  you?: number;
  controller: number | null;
  controller_fresh: boolean;
  clients: number;
  bench?: { key: boolean; igniter: boolean; motor_loaded: boolean; tc_unplugged: boolean; state: string };
}

export class BridgeSource implements Source {
  readonly kind = 'bridge';
  label = 'bridge';
  hands: BenchHands | null = null;
  private ws: WebSocket | null = null;
  private you: number | null = null;
  private controller: number | null = null;
  private benchView: BenchView | null = null;
  private on: SourceEvents | null = null;
  private stopped = false;

  constructor(readonly url: string) {}

  canCommand(): boolean {
    return this.ws?.readyState === WebSocket.OPEN && this.you !== null && this.controller === this.you;
  }

  start(on: SourceEvents): Promise<void> {
    this.on = on;
    on.status(`connecting to ${this.url}…`, false);
    return new Promise((resolve, reject) => {
      let ws: WebSocket;
      try {
        ws = new WebSocket(this.url);
      } catch {
        reject(new Error(`"${this.url}" is not a WebSocket address (ws://host:port).`));
        return;
      }
      ws.binaryType = 'arraybuffer';
      this.ws = ws;
      let opened = false;
      ws.onopen = () => {
        opened = true;
        resolve();
      };
      ws.onerror = () => {
        if (!opened) reject(new Error(`No bridge answered at ${this.url}. Is \`hotfire serve\` running?`));
      };
      ws.onclose = () => {
        if (!this.stopped) on.status('bridge closed', false);
        on.control?.(false, 'disconnected');
      };
      ws.onmessage = (m) => {
        if (typeof m.data !== 'string') {
          on.bytes(new Uint8Array(m.data as ArrayBuffer));
          return;
        }
        const msg = JSON.parse(m.data);
        if (msg.type === 'welcome') {
          this.you = msg.you;
          this.label = msg.kind === 'simulator' ? 'bridge · simulated stand' : 'bridge · ' + msg.link;
          on.status(this.label, true);
          if (msg.kind === 'simulator') this.hands = this.makeHands();
          ws.send(JSON.stringify({ op: 'take' }));
        } else if (msg.type === 'status') {
          this.status(msg as BridgeStatus);
        } else if (msg.type === 'refused') {
          on.notice?.(`Bridge: ${msg.why}`);
        }
      };
    });
  }

  private status(s: BridgeStatus): void {
    this.controller = s.controller;
    const mine = this.you !== null && s.controller === this.you;
    const note = mine
      ? 'you have control'
      : s.controller === null
        ? 'nobody in control'
        : `watching · client ${s.controller} in control`;
    this.on?.control?.(mine, note);
    if (s.bench) {
      this.benchView = {
        key: s.bench.key,
        igniter: s.bench.igniter,
        motorLoaded: s.bench.motor_loaded,
        tcUnplugged: s.bench.tc_unplugged,
        state: State[s.bench.state as keyof typeof State],
        burning: false,
      };
    }
  }

  private makeHands(): BenchHands {
    const op = async (fields: Record<string, unknown>) => {
      this.ws?.send(JSON.stringify({ op: 'bench', ...fields }));
    };
    return {
      setKey: (on) => op({ key: on }),
      setIgniter: (on) => op({ igniter: on }),
      setThermocouple: (p) => op({ thermocouple: p }),
      reload: () => op({ reload: true }),
      view: () => this.benchView,
    };
  }

  takeControl(): void {
    this.ws?.send(JSON.stringify({ op: 'take' }));
  }

  send(frame: Uint8Array): void {
    if (this.canCommand()) this.ws?.send(frame);
  }

  stop(): void {
    this.stopped = true;
    this.ws?.close();
  }
}

// Minimal Web Serial typings (the API is not in TypeScript's DOM lib yet).
interface SerialPortLike {
  open(o: { baudRate: number }): Promise<void>;
  close(): Promise<void>;
  readable: ReadableStream<Uint8Array> | null;
  writable: WritableStream<Uint8Array> | null;
}
interface SerialLike {
  requestPort(o?: { filters?: { usbVendorId: number }[] }): Promise<SerialPortLike>;
}

/** USB vendor ids of the bridges ESP32 boards use (CP210x, CH34x, FTDI, Espressif). */
const ESP_VENDORS = [0x10c4, 0x1a86, 0x0403, 0x303a];

export const serialSupported = (): boolean => 'serial' in navigator;

export class SerialSource implements Source {
  readonly kind = 'serial';
  readonly label = 'USB serial';
  readonly hands = null;
  private port: SerialPortLike | null = null;
  private reader: ReadableStreamDefaultReader<Uint8Array> | null = null;
  private writer: WritableStreamDefaultWriter<Uint8Array> | null = null;
  private stopped = false;

  canCommand(): boolean {
    return this.writer !== null;
  }

  async start(on: SourceEvents): Promise<void> {
    const serial = (navigator as unknown as { serial?: SerialLike }).serial;
    if (!serial) throw new Error('This browser has no Web Serial. Use Chrome or Edge, or the bridge.');
    on.status('choose the board…', false);
    const port = await serial.requestPort({ filters: ESP_VENDORS.map((usbVendorId) => ({ usbVendorId })) });
    await port.open({ baudRate: 921_600 });
    this.port = port;
    this.writer = port.writable?.getWriter() ?? null;
    on.status('USB · 921 600 baud', true);
    on.control?.(true, 'you have control');
    void this.readLoop(on);
  }

  private async readLoop(on: SourceEvents): Promise<void> {
    while (this.port?.readable && !this.stopped) {
      this.reader = this.port.readable.getReader();
      try {
        for (;;) {
          const { value, done } = await this.reader.read();
          if (done) break;
          if (value) on.bytes(value);
        }
      } catch {
        on.status('USB link lost', false);
        break;
      } finally {
        this.reader.releaseLock();
      }
    }
  }

  send(frame: Uint8Array): void {
    void this.writer?.write(frame);
  }

  stop(): void {
    this.stopped = true;
    void (async () => {
      try {
        await this.reader?.cancel();
        this.writer?.releaseLock();
        await this.port?.close();
      } catch {
        /* already gone */
      }
    })();
  }
}

export { BenchError };

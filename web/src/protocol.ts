// Hotfire wire protocol, browser side. A line-for-line port of hotfire/protocol.py;
// both are checked against tests/golden/frames.txt (see test/protocol.test.ts).
//
//   wire    = COBS(payload || crc16_le(payload)) || 0x00
//   payload = type:u8 seq:u16 t_us:u32 body...   (little-endian)

export const PROTOCOL_VERSION = 1;
const MAX_PAYLOAD = 64;

export enum FrameType {
  Hello = 0x01,
  Sample = 0x02,
  Event = 0x03,
  Command = 0x10,
  Calibrate = 0x11,
}

export const Flag = {
  KEY: 0x01,
  CONTINUITY: 0x02,
  RELAY: 0x04,
  TC_FAULT: 0x08,
  LOADCELL_FAULT: 0x10,
  HEARTBEAT: 0x20,
} as const;

export interface Hello {
  type: 'hello';
  seq: number;
  tUs: number;
  protocol: number;
  sampleHz: number;
  countsPerNewton: number;
  zeroOffset: number;
}
export interface Sample {
  type: 'sample';
  seq: number;
  tUs: number;
  loadRaw: number;
  tempQ: number;
  state: number;
  flags: number;
}
export interface Event {
  type: 'event';
  seq: number;
  tUs: number;
  from: number;
  to: number;
  reason: number;
}
export interface Command {
  type: 'command';
  seq: number;
  tUs: number;
  command: number;
}
export interface Calibrate {
  type: 'calibrate';
  seq: number;
  tUs: number;
  countsPerNewton: number;
  zeroOffset: number;
}
export type Frame = Hello | Sample | Event | Command | Calibrate;

const BODY_LEN: Record<number, number> = {
  [FrameType.Hello]: 11,
  [FrameType.Sample]: 8,
  [FrameType.Event]: 3,
  [FrameType.Command]: 1,
  [FrameType.Calibrate]: 8,
};

export class ProtocolError extends Error {}

const CRC_TABLE = (() => {
  const t = new Uint16Array(256);
  for (let i = 0; i < 256; i++) {
    let c = i << 8;
    for (let k = 0; k < 8; k++) c = c & 0x8000 ? ((c << 1) ^ 0x1021) & 0xffff : (c << 1) & 0xffff;
    t[i] = c;
  }
  return t;
})();

/** CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF, no reflection, check("123456789") = 0x29B1. */
export function crc16(data: Uint8Array, crc = 0xffff): number {
  for (const b of data) crc = ((crc << 8) & 0xffff) ^ CRC_TABLE[((crc >> 8) ^ b) & 0xff];
  return crc;
}

export function cobsEncode(data: Uint8Array): Uint8Array {
  const out: number[] = [0];
  let codeAt = 0;
  let code = 1;
  for (const b of data) {
    if (b === 0) {
      out[codeAt] = code;
      codeAt = out.length;
      out.push(0);
      code = 1;
    } else {
      out.push(b);
      code++;
      if (code === 0xff) {
        out[codeAt] = code;
        codeAt = out.length;
        out.push(0);
        code = 1;
      }
    }
  }
  out[codeAt] = code;
  return Uint8Array.from(out);
}

export function cobsDecode(data: Uint8Array): Uint8Array {
  const out: number[] = [];
  let i = 0;
  while (i < data.length) {
    const code = data[i];
    if (code === 0) throw new ProtocolError('zero byte inside COBS frame');
    const end = i + code;
    if (end > data.length) throw new ProtocolError('COBS block runs past end of frame');
    for (let k = i + 1; k < end; k++) {
      if (data[k] === 0) throw new ProtocolError('zero byte inside COBS block');
      out.push(data[k]);
    }
    i = end;
    if (code !== 0xff && i < data.length) out.push(0);
  }
  return Uint8Array.from(out);
}

function payloadOf(f: Frame): Uint8Array {
  const type =
    f.type === 'hello'
      ? FrameType.Hello
      : f.type === 'sample'
        ? FrameType.Sample
        : f.type === 'event'
          ? FrameType.Event
          : f.type === 'command'
            ? FrameType.Command
            : FrameType.Calibrate;
  const buf = new ArrayBuffer(7 + BODY_LEN[type]);
  const v = new DataView(buf);
  v.setUint8(0, type);
  v.setUint16(1, f.seq & 0xffff, true);
  v.setUint32(3, f.tUs >>> 0, true);
  switch (f.type) {
    case 'hello':
      v.setUint8(7, f.protocol);
      v.setUint16(8, f.sampleHz, true);
      v.setFloat32(10, f.countsPerNewton, true);
      v.setInt32(14, f.zeroOffset, true);
      break;
    case 'sample':
      v.setInt32(7, f.loadRaw, true);
      v.setInt16(11, f.tempQ, true);
      v.setUint8(13, f.state);
      v.setUint8(14, f.flags);
      break;
    case 'event':
      v.setUint8(7, f.from);
      v.setUint8(8, f.to);
      v.setUint8(9, f.reason);
      break;
    case 'command':
      v.setUint8(7, f.command);
      break;
    case 'calibrate':
      v.setFloat32(7, f.countsPerNewton, true);
      v.setInt32(11, f.zeroOffset, true);
      break;
  }
  return new Uint8Array(buf);
}

/** Frame -> wire bytes, including the trailing 0x00 delimiter. */
export function encode(f: Frame): Uint8Array {
  const p = payloadOf(f);
  const withCrc = new Uint8Array(p.length + 2);
  withCrc.set(p);
  const crc = crc16(p);
  withCrc[p.length] = crc & 0xff;
  withCrc[p.length + 1] = crc >> 8;
  const body = cobsEncode(withCrc);
  const out = new Uint8Array(body.length + 1);
  out.set(body);
  return out;
}

export function decodePayload(p: Uint8Array): Frame {
  if (p.length < 7) throw new ProtocolError('frame too short');
  const v = new DataView(p.buffer, p.byteOffset, p.byteLength);
  const type = v.getUint8(0);
  const want = BODY_LEN[type];
  if (want === undefined) throw new ProtocolError(`unknown frame type 0x${type.toString(16)}`);
  if (p.length !== 7 + want) throw new ProtocolError('wrong body length');
  const seq = v.getUint16(1, true);
  const tUs = v.getUint32(3, true);
  switch (type) {
    case FrameType.Hello:
      return {
        type: 'hello',
        seq,
        tUs,
        protocol: v.getUint8(7),
        sampleHz: v.getUint16(8, true),
        countsPerNewton: v.getFloat32(10, true),
        zeroOffset: v.getInt32(14, true),
      };
    case FrameType.Sample:
      return {
        type: 'sample',
        seq,
        tUs,
        loadRaw: v.getInt32(7, true),
        tempQ: v.getInt16(11, true),
        state: v.getUint8(13),
        flags: v.getUint8(14),
      };
    case FrameType.Event:
      return { type: 'event', seq, tUs, from: v.getUint8(7), to: v.getUint8(8), reason: v.getUint8(9) };
    case FrameType.Command:
      return { type: 'command', seq, tUs, command: v.getUint8(7) };
    default:
      return {
        type: 'calibrate',
        seq,
        tUs,
        countsPerNewton: v.getFloat32(7, true),
        zeroOffset: v.getInt32(11, true),
      };
  }
}

/** Decode one frame's wire bytes (without the 0x00 delimiter). */
export function decode(wire: Uint8Array): Frame {
  if (wire.length && wire[wire.length - 1] === 0) wire = wire.subarray(0, wire.length - 1);
  const raw = cobsDecode(wire);
  if (raw.length < 9) throw new ProtocolError('frame too short');
  const p = raw.subarray(0, raw.length - 2);
  const got = raw[raw.length - 2] | (raw[raw.length - 1] << 8);
  if (crc16(p) !== got) throw new ProtocolError('CRC mismatch');
  return decodePayload(p);
}

/** Incremental decoder: feed arbitrary chunks, get whole frames; resyncs on 0x00. */
export class StreamDecoder {
  private buf = new Uint8Array(2 * MAX_PAYLOAD);
  private n = 0;
  private overflow = false;
  errors = 0;
  frames = 0;

  feed(chunk: Uint8Array): Frame[] {
    const out: Frame[] = [];
    for (const b of chunk) {
      if (b !== 0) {
        if (this.n < this.buf.length) this.buf[this.n++] = b;
        else this.overflow = true;
        continue;
      }
      if (this.n > 0) {
        if (this.overflow) {
          this.errors++;
        } else {
          try {
            out.push(decode(this.buf.slice(0, this.n)));
            this.frames++;
          } catch {
            this.errors++;
          }
        }
      }
      this.n = 0;
      this.overflow = false;
    }
    return out;
  }
}

/** Extends a wrapping unsigned counter (t_us: 32 bits, seq: 16 bits) to a monotonic number. */
export class Unwrapper {
  private last: number | null = null;
  private offset = 0;
  constructor(private readonly bits: number) {}
  next(v: number): number {
    const mod = 2 ** this.bits;
    if (this.last !== null && v < this.last && this.last - v > mod / 2) this.offset += mod;
    this.last = v;
    return v + this.offset;
  }
}

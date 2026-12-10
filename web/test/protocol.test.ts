import { describe, expect, it } from 'vitest';
import { cobsDecode, cobsEncode, crc16, decode, encode, StreamDecoder, Unwrapper } from '../src/protocol';
import { hex, readRepo, toHex } from './golden';

const golden = readRepo('tests/golden/frames.txt')
  .split('\n')
  .filter((l) => l && !l.startsWith('#'))
  .map((l) => l.split(' ') as [string, string, string]);

describe('protocol', () => {
  it('has the CRC-16/CCITT-FALSE check value', () => {
    expect(crc16(new TextEncoder().encode('123456789'))).toBe(0x29b1);
  });

  it.each(golden)('decodes and re-encodes the golden frame %s byte for byte', (_name, _payload, wire) => {
    const bytes = hex(wire);
    const frame = decode(bytes);
    expect(toHex(encode(frame))).toBe(wire);
  });

  it('round-trips COBS through long zero-free runs and zeros', () => {
    const data = new Uint8Array(600).map((_, i) => (i % 97 === 0 ? 0 : (i * 7) & 0xff || 1));
    const enc = cobsEncode(data);
    expect(enc.includes(0)).toBe(false);
    expect(Array.from(cobsDecode(enc))).toEqual(Array.from(data));
  });

  it('resynchronises after corruption and counts the bad frame', () => {
    const good = golden.map(([, , w]) => hex(w));
    const bad = good[1].slice();
    bad[4] ^= 0x40;
    const stream = new Uint8Array([...good[0], ...bad, ...good[2]]);
    const dec = new StreamDecoder();
    const frames = [...dec.feed(stream.subarray(0, 7)), ...dec.feed(stream.subarray(7))];
    expect(frames.length).toBe(2);
    expect(dec.errors).toBe(1);
  });

  it('unwraps a 16-bit counter', () => {
    const u = new Unwrapper(16);
    expect([65534, 65535, 0, 1].map((v) => u.next(v))).toEqual([65534, 65535, 65536, 65537]);
  });
});

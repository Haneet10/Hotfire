import { expect, it } from 'vitest';
import { Interlock } from '../src/interlock';
import { readRepo } from './golden';

it('replays every golden interlock step exactly like the Python and C++ ports', () => {
  let lock = new Interlock();
  let steps = 0;
  for (const line of readRepo('tests/golden/interlock.txt').split('\n')) {
    if (!line || line.startsWith('#')) continue;
    if (line.startsWith('scenario')) {
      lock = new Interlock();
      continue;
    }
    const v = line.split(' ').map(Number);
    const [now, key, cont, fault, cmd, state, relay, n] = v;
    const trs = lock.step({ nowMs: now, key: key === 1, continuity: cont === 1, fault: fault === 1, cmd });
    const got = [lock.state, lock.relay ? 1 : 0, trs.length, ...trs.flatMap((t) => [t.src, t.dst, t.reason])];
    expect(got, line).toEqual([state, relay, n, ...v.slice(8)]);
    steps++;
  }
  expect(steps).toBeGreaterThan(2500);
});

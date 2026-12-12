/** Markdown tables for docs/hardware.md, generated from the Build view's data. */
import { PHASES } from './checklist';
import { BOM, PINS } from './wiring';

const cell = (s: string | number) => String(s).replace(/\|/g, '\\|');

export function hardwareDocBlocks(): Record<string, string> {
  const pins = ['| GPIO | Signal | Goes to | Notes |', '| --- | --- | --- | --- |', ...PINS.map((p) => `| ${p.gpio} | ${cell(p.signal)} | ${cell(p.to)} | ${cell(p.note)} |`)];
  const bom = ['| Ref | Part | Spec | Qty | Why |', '| --- | --- | --- | ---: | --- |', ...BOM.map((p) => `| ${p.ref} | ${cell(p.part)} | ${cell(p.spec)} | ${p.qty} | ${cell(p.why)} |`)];
  const checklist = PHASES.flatMap((ph) => [`**${ph.title}**`, '', ...ph.steps.map((s) => `- [ ] ${s.text}${s.why ? ` ${s.why}` : ''}`), '']);
  return { pins: pins.join('\n'), bom: bom.join('\n'), checklist: checklist.join('\n').trimEnd() };
}

/** Replace the text between `<!-- name:start -->` and `<!-- name:end -->`. */
export function spliceBlocks(doc: string, blocks: Record<string, string>): string {
  let out = doc;
  for (const [name, body] of Object.entries(blocks)) {
    const re = new RegExp(`(<!-- ${name}:start -->\\n)[\\s\\S]*?(<!-- ${name}:end -->)`);
    if (!re.test(out)) throw new Error(`docs/hardware.md has no ${name} block`);
    out = out.replace(re, `$1${body}\n$2`);
  }
  return out;
}

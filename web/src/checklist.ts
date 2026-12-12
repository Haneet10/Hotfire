/**
 * Range-safety checklist for a static fire. The steps follow the NAR High Power
 * Rocketry Safety Code (ignition interlock, 60 s misfire wait, personnel distance
 * table) and NFPA 1127, adapted to a fixed test stand. They are a starting point
 * for your own range's procedure, not a replacement for it or for your RSO.
 */

export interface Step {
  id: string;
  text: string;
  /** Short why, shown under the step. */
  why?: string;
}
export interface Phase {
  id: string;
  title: string;
  steps: Step[];
}

export const PHASES: readonly Phase[] = [
  {
    id: 'before',
    title: 'Before the day',
    steps: [
      { id: 'law', text: 'Check what your country and range require to make and fire a research motor.', why: 'Propellant making is licensed in many places (in Canada, by NRCan’s Explosives Regulatory Division). Fire under a club or university program with an RSO.' },
      { id: 'cal', text: 'Calibrate the load cell with a known mass and note the slope.', why: '`hotfire calibrate` stores it on the board. A slope that moved more than 1 % since last time means something shifted.' },
      { id: 'bench', text: 'Dry-run the whole sequence on the bench with a bulb or e-match tester in place of the igniter.', why: 'Proves the relay, key, continuity sense and abort before any energetics are near.' },
      { id: 'proof', text: 'Proof-test the stand with a static load of at least 2× the expected peak thrust.' },
    ],
  },
  {
    id: 'setup',
    title: 'Setting up',
    steps: [
      { id: 'site', text: 'Clear the area and set the personnel line: at least 30 m (100 ft) for an H motor, upwind.', why: 'NAR HPR Safety Code minimum personnel distance for up to 640 N·s. More for a first fire.' },
      { id: 'fire', text: 'Have a fire extinguisher and a bucket of water at the personnel line.' },
      { id: 'anchor', text: 'Anchor the stand so it cannot move: weight or stakes rated for several times the peak thrust.' },
      { id: 'nozzle', text: 'Point the nozzle away from people, buildings and dry grass.' },
      { id: 'battery', text: 'Leave the firing battery disconnected and the key in the RSO’s pocket.' },
      { id: 'tare', text: 'Mount the motor without an igniter, then tare the load cell.', why: 'The tare should take out the motor’s weight on a vertical stand and any preload on a horizontal one.' },
      { id: 'tc', text: 'Clamp the thermocouple to the case and check it reads ambient.' },
    ],
  },
  {
    id: 'arming',
    title: 'Arming',
    steps: [
      { id: 'clear', text: 'Everyone except the person fitting the igniter is behind the line.' },
      { id: 'igniter', text: 'Fit the igniter last, with the key out and the battery disconnected.', why: 'The igniter goes in only when the motor is on the stand, as for a rocket on the pad.' },
      { id: 'lead', text: 'Walk the firing lead back to the line, then connect the battery.' },
      { id: 'cont', text: 'Check the console shows igniter continuity.' },
      { id: 'call', text: 'Announce the fire and get the RSO’s go. Key in, arm, count down out loud.' },
    ],
  },
  {
    id: 'after',
    title: 'After the fire',
    steps: [
      { id: 'safe', text: 'Key out, battery disconnected before anyone walks forward.' },
      { id: 'cool', text: 'Wait for the case to cool; the thermocouple trace shows when it is safe to touch.' },
      { id: 'save', text: 'Save the capture and open the report while the stand is still set up.' },
    ],
  },
  {
    id: 'misfire',
    title: 'If it does not light',
    steps: [
      { id: 'mf-key', text: 'Abort, take the key out and disconnect the battery.' },
      { id: 'mf-wait', text: 'Wait at least 60 seconds before anyone approaches.', why: 'NAR HPR Safety Code, Misfires. Many ranges wait longer for research motors.' },
      { id: 'mf-one', text: 'One person approaches to replace the igniter; everyone else stays behind the line.' },
    ],
  },
];

export const STORAGE_KEY = 'hotfire-checklist-v1';

export function allStepIds(phases: readonly Phase[] = PHASES): string[] {
  return phases.flatMap((p) => p.steps.map((s) => `${p.id}.${s.id}`));
}

/** Read saved ticks, ignoring anything malformed or no longer on the list. */
export function loadTicks(raw: string | null, phases: readonly Phase[] = PHASES): Set<string> {
  const valid = new Set(allStepIds(phases));
  try {
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(parsed)) return new Set();
    return new Set(parsed.filter((x): x is string => typeof x === 'string' && valid.has(x)));
  } catch {
    return new Set();
  }
}

export function saveTicks(ticks: Set<string>): string {
  return JSON.stringify([...ticks].sort());
}

export function progress(ticks: Set<string>, phase?: Phase): { done: number; total: number } {
  const ids = phase ? phase.steps.map((s) => `${phase.id}.${s.id}`) : allStepIds();
  return { done: ids.filter((id) => ticks.has(id)).length, total: ids.length };
}

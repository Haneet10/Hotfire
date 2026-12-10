// Ignition interlock, browser port of hotfire/interlock.py (the reference model).
// test/interlock.test.ts replays tests/golden/interlock.txt, the same 2 596 steps the
// C++ firmware port replays, so the three implementations cannot drift apart.

export enum State {
  SAFE = 0,
  ARMED = 1,
  COUNTDOWN = 2,
  FIRING = 3,
  LOCKOUT = 4,
}

export enum Cmd {
  NONE = 0,
  ARM = 1,
  DISARM = 2,
  FIRE = 3,
  ABORT = 4,
  TARE = 5,
  HEARTBEAT = 6,
}

export enum Reason {
  NONE = 0,
  ARMED_OK = 1,
  DISARM_CMD = 2,
  ABORT_CMD = 3,
  KEY_OFF = 4,
  CONTINUITY_LOST = 5,
  HEARTBEAT_LOST = 6,
  ARM_TIMEOUT = 7,
  COUNTDOWN_DONE = 8,
  FIRE_COMPLETE = 9,
  SENSOR_FAULT = 10,
  FAULT_CLEARED = 11,
  REFUSED_KEY = 12,
  REFUSED_CONTINUITY = 13,
  REFUSED_FAULT = 14,
  REFUSED_KEY_CYCLE = 15,
  REFUSED_STATE = 16,
  FIRE_CMD = 17,
  REFUSED_VALUE = 18,
}

/** Operator-facing wording for every reason code. */
export const REASON_TEXT: Record<Reason, string> = {
  [Reason.NONE]: '',
  [Reason.ARMED_OK]: 'armed',
  [Reason.DISARM_CMD]: 'disarmed by the operator',
  [Reason.ABORT_CMD]: 'aborted by the operator',
  [Reason.KEY_OFF]: 'arm key turned off',
  [Reason.CONTINUITY_LOST]: 'igniter continuity lost',
  [Reason.HEARTBEAT_LOST]: 'console heartbeat lost',
  [Reason.ARM_TIMEOUT]: 'armed too long without firing',
  [Reason.COUNTDOWN_DONE]: 'countdown complete, relay closed',
  [Reason.FIRE_COMPLETE]: 'fire pulse complete',
  [Reason.SENSOR_FAULT]: 'sensor fault',
  [Reason.FAULT_CLEARED]: 'fault cleared',
  [Reason.REFUSED_KEY]: 'refused: the arm key is off',
  [Reason.REFUSED_CONTINUITY]: 'refused: no igniter continuity',
  [Reason.REFUSED_FAULT]: 'refused: a sensor is faulted',
  [Reason.REFUSED_KEY_CYCLE]: 'refused: cycle the arm key first',
  [Reason.REFUSED_STATE]: 'refused: not allowed in this state',
  [Reason.FIRE_CMD]: 'fire command, countdown started',
  [Reason.REFUSED_VALUE]: 'refused: value out of range',
};

export interface Config {
  heartbeat_timeout_ms: number;
  countdown_ms: number;
  fire_pulse_ms: number;
  arm_timeout_ms: number;
}

export const DEFAULT_CONFIG: Config = {
  heartbeat_timeout_ms: 500,
  countdown_ms: 3000,
  fire_pulse_ms: 1500,
  arm_timeout_ms: 60_000,
};

export interface Inputs {
  nowMs: number;
  key: boolean;
  continuity: boolean;
  fault: boolean;
  cmd: Cmd;
}

export interface Transition {
  src: State;
  dst: State;
  reason: Reason;
}

export class Interlock {
  state = State.SAFE;
  enteredMs = 0;
  lastHeartbeatMs: number | null = null;
  keyCycleRequired = false;

  constructor(readonly config: Config = DEFAULT_CONFIG) {}

  get relay(): boolean {
    return this.state === State.FIRING;
  }

  heartbeatOk(nowMs: number): boolean {
    return this.lastHeartbeatMs !== null && nowMs - this.lastHeartbeatMs <= this.config.heartbeat_timeout_ms;
  }

  private go(dst: State, reason: Reason, now: number): Transition {
    const src = this.state;
    this.state = dst;
    this.enteredMs = now;
    if ((dst === State.SAFE || dst === State.LOCKOUT) && src !== State.SAFE) this.keyCycleRequired = true;
    return { src, dst, reason };
  }

  private refuse(reason: Reason): Transition {
    return { src: this.state, dst: this.state, reason };
  }

  /** Advance one tick. Order matches the Python reference and the firmware exactly. */
  step(inp: Inputs): Transition[] {
    const now = inp.nowMs;
    const cfg = this.config;
    if (inp.cmd !== Cmd.NONE) this.lastHeartbeatMs = now;
    if (!inp.key) this.keyCycleRequired = false;

    if (inp.fault && this.state !== State.LOCKOUT) return [this.go(State.LOCKOUT, Reason.SENSOR_FAULT, now)];
    if (this.state === State.LOCKOUT) {
      if (!inp.fault && !inp.key) {
        const t = this.go(State.SAFE, Reason.FAULT_CLEARED, now);
        this.keyCycleRequired = false;
        return [t];
      }
      return [];
    }

    const live = this.state === State.ARMED || this.state === State.COUNTDOWN || this.state === State.FIRING;
    if (live) {
      if (inp.cmd === Cmd.ABORT) return [this.go(State.SAFE, Reason.ABORT_CMD, now)];
      if (!inp.key) return [this.go(State.SAFE, Reason.KEY_OFF, now)];
    }
    switch (this.state) {
      case State.SAFE:
        if (inp.cmd === Cmd.ARM) {
          const r = this.armRefusal(inp);
          return [r === null ? this.go(State.ARMED, Reason.ARMED_OK, now) : this.refuse(r)];
        }
        if (inp.cmd === Cmd.FIRE) return [this.refuse(Reason.REFUSED_STATE)];
        return [];
      case State.ARMED:
        if (inp.cmd === Cmd.DISARM) return [this.go(State.SAFE, Reason.DISARM_CMD, now)];
        if (!inp.continuity) return [this.go(State.SAFE, Reason.CONTINUITY_LOST, now)];
        if (!this.heartbeatOk(now)) return [this.go(State.SAFE, Reason.HEARTBEAT_LOST, now)];
        if (now - this.enteredMs >= cfg.arm_timeout_ms) return [this.go(State.SAFE, Reason.ARM_TIMEOUT, now)];
        if (inp.cmd === Cmd.FIRE) return [this.go(State.COUNTDOWN, Reason.FIRE_CMD, now)];
        return [];
      case State.COUNTDOWN:
        if (inp.cmd === Cmd.DISARM) return [this.go(State.SAFE, Reason.DISARM_CMD, now)];
        if (!inp.continuity) return [this.go(State.SAFE, Reason.CONTINUITY_LOST, now)];
        if (!this.heartbeatOk(now)) return [this.go(State.SAFE, Reason.HEARTBEAT_LOST, now)];
        if (now - this.enteredMs >= cfg.countdown_ms) return [this.go(State.FIRING, Reason.COUNTDOWN_DONE, now)];
        return [];
      case State.FIRING:
        if (now - this.enteredMs >= cfg.fire_pulse_ms) return [this.go(State.SAFE, Reason.FIRE_COMPLETE, now)];
        return [];
      default:
        return [];
    }
  }

  private armRefusal(inp: Inputs): Reason | null {
    if (!inp.key) return Reason.REFUSED_KEY;
    if (this.keyCycleRequired) return Reason.REFUSED_KEY_CYCLE;
    if (!inp.continuity) return Reason.REFUSED_CONTINUITY;
    return null;
  }
}

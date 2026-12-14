/**
 * Task 5.3 — agent fitness test.
 *
 * A fitness test invokes ONE registered agent runtime with a single sample tick
 * payload (no full match) to confirm the ARN is reachable, the caller's IAM can
 * invoke it, and it returns a parseable command. It returns the validated shape
 *:
 *   { success, responseTimeMs, iamOk, runtimeStatus, runtimeVersion, endpointCount }
 * and yields the last-fitness fields to persist on the agent slot (Req 2.7).
 *
 * The AWS calls are injected as a `RuntimeProber` so this logic is unit-testable
 * offline; the handler supplies a real prober backed by the Bedrock AgentCore
 * SDK. A bad/unreachable ARN produces a recorded FAIL result — never a throw.
 */

import { randomUUID } from 'crypto';
import { isValidAgentCoreArn } from './validation';

export interface FitnessResult {
  success: boolean;
  responseTimeMs: number;
  iamOk: boolean;
  runtimeStatus: string;      // READY | NOT_READY | UNKNOWN | ...
  runtimeVersion: string;     // e.g. "4" ("" when unknown)
  endpointCount: number;
}

/** Fields persisted onto the agent slot after a fitness run. */
export interface LastFitness {
  lastFitnessStatus: 'PASS' | 'FAIL';
  lastFitnessAt: string;
  lastFitnessError: string | null;
  lastFitnessArn: string;
}

/** Describe-runtime metadata the control-plane returns. */
export interface RuntimeDescription {
  status: string;
  version: string;
  endpointCount: number;
}

/** Recent usage metrics for a runtime (CloudWatch; nulls when unavailable). */
export interface RuntimeMetrics {
  invocations: number | null;
  avgLatencyMs: number | null;
  tokens: number | null;
  windowHours: number;
}

export interface RuntimeProber {
  /** Describe the runtime (control plane). Throw on access/not-found. */
  describe(arn: string): Promise<RuntimeDescription>;
  /** Invoke the runtime once with the sample payload; return its raw reply text. */
  /**
   * Invoke the runtime once with the sample payload; return its raw reply text.
   * `sessionId` lets the caller reuse ONE warm session across several invokes
   * (so steady-state latency is measured, not cold-start). When omitted the
   * prober mints a fresh session.
   */
  invoke(arn: string, payload: unknown, sessionId?: string): Promise<string>;
  /** Best-effort recent usage metrics (never throws; nulls when unavailable). */
  metrics?(arn: string, windowHours?: number): Promise<RuntimeMetrics>;
}

/**
 * Fitness-probe timing config (Issue): run several warm-up ticks on ONE reused
 * session, drop the first (cold start), and average the rest. 6 total invokes → time + average the last 5.
 */
export const FITNESS_TOTAL_INVOKES = 6;
export const FITNESS_WARMUP_INVOKES = 1;   // discarded (cold start)

/** A minimal, valid per-tick payload the agent should answer (player 0 / GK). */
export function sampleTickPayload(): unknown {
  return {
    gameState: {
      tick: 0,
      gameTime: 0,
      playMode: 'KICK_OFF',
      score: { home: 0, away: 0 },
      ball: { position: { x: 0, y: 0 }, velocity: { x: 0, y: 0 }, isFree: true, possessionAgentId: null },
      players: [],
      teamChat: [],
    },
    teamId: 0,
    myPlayers: [0],
  };
}

/**
 * Extract the JSON command payload from a raw AgentCore reply.
 *
 * AgentCore Runtime streams responses as Server-Sent Events: the body looks
 * like `data: "<json>"\n\n` (one or more frames), and the quoted value is often
 * a JSON *string* that itself contains the command array (double-encoded). This
 * normalises all of that to the inner payload text so `replyIsParseable` can
 * validate the actual commands. Plain-JSON replies pass through unchanged.
 */
export function extractReplyPayload(raw: string): string {
  if (!raw) return '';
  let text = raw.trim();
  // Collect SSE `data:` lines (there may be several); join their values.
  if (/^data:/m.test(text)) {
    const parts = text.split(/\r?\n/)
      .filter((l) => l.startsWith('data:'))
      .map((l) => l.slice(5).trim())
      .filter((v) => v && v !== '[DONE]');
    text = parts.join('');
  }
  // Unwrap a JSON-string wrapper (double-encoding): `"[{...}]"` -> `[{...}]`.
  if (text.startsWith('"') && text.endsWith('"')) {
    try { const inner = JSON.parse(text); if (typeof inner === 'string') text = inner; } catch { /* leave as-is */ }
  }
  return text.trim();
}

/** True if the reply parses to a non-empty command array (a "parseable command"). */
export function replyIsParseable(raw: string): boolean {
  const text = extractReplyPayload(raw);
  if (!text) return false;
  try {
    const parsed = JSON.parse(text);
    if (Array.isArray(parsed)) return parsed.length > 0 && typeof parsed[0]?.commandType === 'string';
    if (parsed && typeof parsed === 'object') return typeof (parsed as any).commandType === 'string';
    return false;
  } catch {
    return false;
  }
}

const IAM_DENIAL = /accessdenied|not authorized|forbidden|execute-api:invoke/i;

/**
 * Run a fitness test against one agent ARN. Never throws: any failure is
 * captured into a FAIL result + error string.
 *
 * @param arn    the agent runtime ARN
 * @param prober injected AWS-backed prober (describe + invoke)
 * @param now    clock (ms) injectable for deterministic timing in tests
 */
export async function runFitnessTest(
  arn: string,
  prober: RuntimeProber,
  now: () => number = () => Date.now(),
): Promise<{ result: FitnessResult; last: LastFitness }> {
  const at = new Date().toISOString();

  if (!isValidAgentCoreArn(arn)) {
    return {
      result: { success: false, responseTimeMs: 0, iamOk: false, runtimeStatus: 'INVALID_ARN', runtimeVersion: '', endpointCount: 0 },
      last: { lastFitnessStatus: 'FAIL', lastFitnessAt: at, lastFitnessError: 'malformed AgentCore runtime ARN', lastFitnessArn: arn },
    };
  }

  // Control-plane describe (status/version/endpoints + a cheap IAM signal).
  let desc: RuntimeDescription = { status: 'UNKNOWN', version: '', endpointCount: 0 };
  let iamOk = true;
  try {
    desc = await prober.describe(arn);
  } catch (e) {
    const msg = String(e);
    // Log the real exception so UNREACHABLE causes are diagnosable in CloudWatch
    // (the result body only carries a truncated string).
    try { console.error('[fitness] describe failed:', (e as any)?.stack || msg); } catch { /* noop */ }
    if (IAM_DENIAL.test(msg)) iamOk = false;
    return {
      result: { success: false, responseTimeMs: 0, iamOk, runtimeStatus: 'UNREACHABLE', runtimeVersion: '', endpointCount: 0 },
      last: { lastFitnessStatus: 'FAIL', lastFitnessAt: at, lastFitnessError: msg.slice(0, 300), lastFitnessArn: arn },
    };
  }

  // Data-plane: run FITNESS_TOTAL_INVOKES scrimmage ticks on ONE warm session
  // (the game reuses a session across ticks), discard the first (cold start),
  // and average the latency of the rest. The agent must return a parseable
  // command on the TIMED calls to pass.
  const sessionId = `fitness-${randomUUID()}-${randomUUID()}`;
  const payload = sampleTickPayload();
  let invokeError: string | null = null;
  const timedMs: number[] = [];
  let lastTimedParseable = false;
  let anyParseable = false;

  for (let i = 0; i < FITNESS_TOTAL_INVOKES; i++) {
    const t0 = now();
    let reply = '';
    try {
      reply = await prober.invoke(arn, payload, sessionId);
    } catch (e) {
      const msg = String(e);
      if (IAM_DENIAL.test(msg)) iamOk = false;
      invokeError = msg.slice(0, 300);
      break;   // a thrown invoke fails the whole probe
    }
    const dt = Math.max(0, Math.round(now() - t0));
    const parseable = replyIsParseable(reply);
    anyParseable = anyParseable || parseable;
    // The first FITNESS_WARMUP_INVOKES call(s) are warm-up: not timed/scored.
    if (i >= FITNESS_WARMUP_INVOKES) {
      timedMs.push(dt);
      lastTimedParseable = parseable;
    }
  }

  // Average latency over the timed (post-warm-up) calls.
  const responseTimeMs = timedMs.length
    ? Math.round(timedMs.reduce((a, b) => a + b, 0) / timedMs.length)
    : 0;

  const parseable = invokeError === null && timedMs.length > 0 && lastTimedParseable;
  const success = invokeError === null && parseable && desc.status === 'READY';

  const error = invokeError
    ? invokeError
    : !anyParseable
      ? 'agent did not return a parseable command'
      : !parseable
        ? 'agent reply was not consistently parseable'
        : desc.status !== 'READY'
          ? `runtime status ${desc.status}`
          : null;

  return {
    result: {
      success,
      responseTimeMs,
      iamOk,
      runtimeStatus: desc.status,
      runtimeVersion: desc.version,
      endpointCount: desc.endpointCount,
    },
    last: {
      lastFitnessStatus: success ? 'PASS' : 'FAIL',
      lastFitnessAt: at,
      lastFitnessError: error,
      lastFitnessArn: arn,
    },
  };
}

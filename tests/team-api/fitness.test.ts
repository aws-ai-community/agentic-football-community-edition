/**
 * Task 5.3 tests — agent fitness test: PASS on a reachable ARN, recorded FAIL
 * (no throw) on bad/unreachable/denied ARNs; shape matches the contract.
 * Run: npx vitest run tests/team-api
 */
import { describe, it, expect } from 'vitest';
import {
  runFitnessTest, replyIsParseable, extractReplyPayload, sampleTickPayload, type RuntimeProber,
} from '../../lambda/team-api/fitness';

const ARN = 'arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/example-runtime';
const GOOD_REPLY = JSON.stringify([{ commandType: 'GK_DISTRIBUTE', playerId: 0, parameters: {}, duration: 0 }]);

function prober(over: Partial<RuntimeProber> = {}): RuntimeProber {
  return {
    describe: async () => ({ status: 'READY', version: '4', endpointCount: 1 }),
    invoke: async () => GOOD_REPLY,
    ...over,
  };
}

describe('replyIsParseable', () => {
  it('accepts a command array', () => {
    expect(replyIsParseable(GOOD_REPLY)).toBe(true);
    expect(replyIsParseable('{"commandType":"MOVE_TO","playerId":0}')).toBe(true);
  });
  it('rejects empty / non-command / junk', () => {
    expect(replyIsParseable('')).toBe(false);
    expect(replyIsParseable('[]')).toBe(false);
    expect(replyIsParseable('hello')).toBe(false);
    expect(replyIsParseable('[{"foo":1}]')).toBe(false);
  });
  it('accepts the REAL AgentCore SSE + double-encoded reply', () => {
    // What an AgentCore runtime streams back: an SSE
    // frame whose data value is a JSON *string* containing the command array.
    const sse = 'data: "[{\\"commandType\\":\\"MOVE_TO\\",\\"playerId\\":0,\\"parameters\\":{\\"target_x\\":-7,\\"target_y\\":0.3,\\"sprint\\":false},\\"duration\\":0}]"';
    expect(replyIsParseable(sse)).toBe(true);
    expect(extractReplyPayload(sse)).toContain('"commandType":"MOVE_TO"');
  });
  it('extractReplyPayload leaves plain JSON untouched', () => {
    expect(extractReplyPayload(GOOD_REPLY)).toBe(GOOD_REPLY);
  });
});

describe('sample payload', () => {
  it('is a well-formed single-tick payload', () => {
    const p: any = sampleTickPayload();
    expect(p.teamId).toBe(0);
    expect(p.myPlayers).toEqual([0]);
    expect(p.gameState.playMode).toBe('KICK_OFF');
  });
});

describe('runFitnessTest — PASS (Req 2.7)', () => {
  it('returns the validated shape + PASS on a reachable READY runtime', async () => {
    let t = 1000;
    const { result, last } = await runFitnessTest(ARN, prober(), () => (t += 171));
    expect(result.success).toBe(true);
    expect(result.iamOk).toBe(true);
    expect(result.runtimeStatus).toBe('READY');
    expect(result.runtimeVersion).toBe('4');
    expect(result.endpointCount).toBe(1);
    expect(result.responseTimeMs).toBeGreaterThan(0);
    // shape keys match the contract
    expect(Object.keys(result).sort()).toEqual(
      ['endpointCount', 'iamOk', 'responseTimeMs', 'runtimeStatus', 'runtimeVersion', 'success'],
    );
    expect(last.lastFitnessStatus).toBe('PASS');
    expect(last.lastFitnessError).toBeNull();
    expect(last.lastFitnessArn).toBe(ARN);
  });
});

describe('runFitnessTest — FAIL cases (no throw)', () => {
  it('malformed ARN → FAIL, no AWS call', async () => {
    const { result, last } = await runFitnessTest('not-an-arn', prober());
    expect(result.success).toBe(false);
    expect(result.runtimeStatus).toBe('INVALID_ARN');
    expect(last.lastFitnessStatus).toBe('FAIL');
    expect(last.lastFitnessError).toMatch(/malformed/i);
  });

  it('unreachable runtime (describe throws) → recorded FAIL', async () => {
    const { result, last } = await runFitnessTest(ARN, prober({
      describe: async () => { throw new Error('ResourceNotFoundException: no such runtime'); },
    }));
    expect(result.success).toBe(false);
    expect(result.runtimeStatus).toBe('UNREACHABLE');
    expect(last.lastFitnessStatus).toBe('FAIL');
    expect(last.lastFitnessError).toMatch(/no such runtime/);
  });

  it('IAM denial sets iamOk=false', async () => {
    const { result } = await runFitnessTest(ARN, prober({
      describe: async () => { throw new Error('AccessDeniedException: not authorized to perform bedrock-agentcore:InvokeAgentRuntime'); },
    }));
    expect(result.iamOk).toBe(false);
    expect(result.success).toBe(false);
  });

  it('runtime NOT READY → FAIL with status', async () => {
    const { result, last } = await runFitnessTest(ARN, prober({
      describe: async () => ({ status: 'CREATING', version: '1', endpointCount: 0 }),
    }));
    expect(result.success).toBe(false);
    expect(result.runtimeStatus).toBe('CREATING');
    expect(last.lastFitnessError).toMatch(/CREATING/);
  });

  it('unparseable reply → FAIL', async () => {
    const { result, last } = await runFitnessTest(ARN, prober({
      invoke: async () => 'I think the goalkeeper should move left',
    }));
    expect(result.success).toBe(false);
    expect(last.lastFitnessError).toMatch(/parseable/);
  });

  it('invoke throwing does not crash', async () => {
    const { result } = await runFitnessTest(ARN, prober({
      invoke: async () => { throw new Error('timeout'); },
    }));
    expect(result.success).toBe(false);
    expect(result.runtimeStatus).toBe('READY');   // describe succeeded, invoke failed
  });
});

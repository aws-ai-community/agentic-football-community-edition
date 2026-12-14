/**
 * Task 10.3 tests — narration/summary/coach-chat generation (pure) + handler.
 * Bedrock invoke is injected. Run: npx vitest run tests/league
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';
import {
  generateSummary, buildSummaryPrompt, fallbackOverview, appendNarration,
  emptyNarration, appendCoachChat, validateCoachMessage, toTeamChatLine,
  DEFAULT_MODEL, isPremiumModel, costWarning,
} from '../../lambda/narration/generate';

const MATCH = {
  home_team_name: 'My FC', away_team_name: 'Strands Attackers',
  result: { home_score: 2, away_score: 1 },
  command_tallies: { home: { PRESS_BALL: 120, MOVE_TO: 40, SHOOT: 8 }, away: { PRESS_BALL: 90, PASS: 30 } },
  goals: [{ team_code: 'home', game_time: 30 }, { team_code: 'away', game_time: 70 }, { team_code: 'home', game_time: 110 }],
  went_to_golden_goal: false,
};

// --- model selection / cost ------------------------------------------------
describe('model selection (Req 8.4)', () => {
  it('defaults to a low-cost model', () => {
    expect(DEFAULT_MODEL).toMatch(/micro/);
    expect(isPremiumModel(DEFAULT_MODEL)).toBe(false);
    expect(costWarning(DEFAULT_MODEL)).toBeNull();
  });
  it('flags premium models with a cost warning', () => {
    expect(isPremiumModel('us.amazon.nova-pro-v1:0')).toBe(true);
    expect(costWarning('us.amazon.nova-pro-v1:0')).toMatch(/premium/i);
  });
});

// --- summary ---------------------------------------------------------------
describe('summary (Req 8.2)', () => {
  it('prompt cites the command mix + score', () => {
    const p = buildSummaryPrompt(MATCH);
    expect(p).toMatch(/2-1/);
    expect(p).toMatch(/PRESS_BALL/);
    expect(p).toMatch(/My FC/);
  });
  it('generates the ground-truth shape from the LLM reply', async () => {
    const invoke = vi.fn(async () => 'My FC edged a tight game 2-1. Tip: increase SHOOT volume.');
    const s = await generateSummary(MATCH, { invoke });
    expect(s.overview).toMatch(/2-1/);
    expect(s.coaching_tip).toMatch(/SHOOT/);
    expect(s.goal_sentences.length).toBe(3);
    expect(s.goal_sentences[0]).toMatch(/My FC scored at 30s/);
    expect(s.language).toBe('en');
    expect(s.cached).toBe(false);
  });
  it('falls back deterministically if the LLM call fails', async () => {
    const invoke = vi.fn(async () => { throw new Error('bedrock down'); });
    const s = await generateSummary(MATCH, { invoke });
    expect(s.overview).toBe(fallbackOverview(MATCH));
    expect(s.overview).toMatch(/My FC beat Strands Attackers 2-1/);
  });
});

// --- narration -------------------------------------------------------------
describe('narration (Req 8.1)', () => {
  it('is append-only + sequence-numbered', () => {
    let n = emptyNarration();
    expect(n).toEqual({ lines: [], latestSeq: 0 });
    n = appendNarration(n, ['Kickoff!', 'GOAL for My FC!']);
    expect(n.latestSeq).toBe(2);
    expect(n.lines[1]).toEqual({ seq: 2, text: 'GOAL for My FC!' });
    n = appendNarration(n, ['Full time.']);
    expect(n.latestSeq).toBe(3);
    expect(n.lines.map((l) => l.seq)).toEqual([1, 2, 3]);
  });
});

// --- coach chat ------------------------------------------------------------
describe('coach chat (Req 8.3)', () => {
  it('validates the message', () => {
    expect(validateCoachMessage('').ok).toBe(false);
    expect(validateCoachMessage('x'.repeat(281)).ok).toBe(false);
    expect(validateCoachMessage('  press higher  ').text).toBe('press higher');
  });
  it('appends sequence-numbered chat lines', () => {
    let chat = appendCoachChat([], 'owner-1', 'press higher', () => '2026-01-01T00:00:00Z');
    expect(chat[0]).toEqual({ seq: 1, from: 'owner-1', text: 'press higher', ts: '2026-01-01T00:00:00Z' });
    chat = appendCoachChat(chat, 'owner-1', 'drop deeper', () => '2026-01-01T00:01:00Z');
    expect(chat[1].seq).toBe(2);
  });
  it('converts a chat line to the teamChat payload the engine delivers', () => {
    const chat = appendCoachChat([], 'owner-1', 'shoot more', () => 't');
    const line = toTeamChatLine(chat[0]);
    expect(line).toEqual({ seq: 1, from: 'owner-1', text: 'shoot more', ts: 't' });
  });
});

/**
 * Task 10.3 — narration / summary / coach-chat generation (pure, testable).
 *
 * These build the LLM prompts and shape the responses. The actual Bedrock call is injected (`invoke`)
 * so this module unit-tests offline. The operator selects the model; we default
 * to a low-cost model and flag premium models with a cost warning (Req 8.4).
 *
 *   narration  {lines:[{seq,text}], latestSeq}      append-only commentary
 *   summary    {overview, goal_sentences, coaching_tip, cached, language}
 *   coach-chat {chat:[{seq,from,text,ts}]}          + delivered via teamChat
 */

export type BedrockInvoke = (modelId: string, prompt: string) => Promise<string>;

// Low-cost default; operators may pick a pricier model at their own cost.
export const DEFAULT_MODEL = 'us.amazon.nova-micro-v1:0';

// Models flagged premium — the UI must show a cost warning before selecting.
export const PREMIUM_MODELS = new Set([
  'us.amazon.nova-pro-v1:0',
  'anthropic.claude-3-5-sonnet-20241022-v2:0',
  'anthropic.claude-3-opus-20240229-v1:0',
]);

export function isPremiumModel(modelId: string): boolean {
  return PREMIUM_MODELS.has(modelId);
}

export function costWarning(modelId: string): string | null {
  return isPremiumModel(modelId)
    ? `Model ${modelId} is a premium model and will cost more per match. A low-cost model (${DEFAULT_MODEL}) is recommended.`
    : null;
}

// ---- summary --------------------------------------------------------------

export interface MatchForSummary {
  home_team_name: string;
  away_team_name: string;
  result: { home_score: number; away_score: number };
  command_tallies?: { home?: Record<string, number>; away?: Record<string, number> };
  goals?: Array<{ team_code?: string; game_time?: number }>;
  went_to_golden_goal?: boolean;
}

function topCommands(tallies: Record<string, number> = {}, n = 3): string {
  return Object.entries(tallies)
    .sort((a, b) => b[1] - a[1])
    .slice(0, n)
    .map(([cmd, count]) => `${count} ${cmd}`)
    .join(', ');
}

/** The result phrase, e.g. "beat", "drew with". */
function resultVerb(hs: number, as_: number): string {
  if (hs > as_) return 'beat';
  if (as_ > hs) return 'lost to';
  return 'drew with';
}

/** Prompt that asks the LLM for a short factual summary citing the command mix. */
export function buildSummaryPrompt(m: MatchForSummary): string {
  const { home_team_name: h, away_team_name: a } = m;
  const hs = m.result.home_score;
  const as_ = m.result.away_score;
  const homeMix = topCommands(m.command_tallies?.home);
  const awayMix = topCommands(m.command_tallies?.away);
  const gg = m.went_to_golden_goal ? ' The match went to golden goal.' : '';
  return [
    `Write a concise, factual 2-3 sentence football match summary.`,
    `${h} ${resultVerb(hs, as_)} ${a} ${hs}-${as_}.${gg}`,
    `Command mix — ${h}: ${homeMix || 'n/a'}; ${a}: ${awayMix || 'n/a'}.`,
    `Then give one short coaching tip for the team that could improve.`,
    `Return plain prose, no headings.`,
  ].join('\n');
}

/** A deterministic fallback summary (used if the LLM call fails). */
export function fallbackOverview(m: MatchForSummary): string {
  const { home_team_name: h, away_team_name: a } = m;
  const hs = m.result.home_score, as_ = m.result.away_score;
  const gg = m.went_to_golden_goal ? ' (golden goal)' : '';
  return `${h} ${resultVerb(hs, as_)} ${a} ${hs}-${as_}${gg}.`;
}

export interface SummaryResult {
  overview: string;
  goal_sentences: string[];
  coaching_tip: string;
  cached: boolean;
  language: string;
}

export async function generateSummary(
  m: MatchForSummary,
  opts: { modelId?: string; language?: string; invoke: BedrockInvoke; cached?: boolean },
): Promise<SummaryResult> {
  const modelId = opts.modelId || DEFAULT_MODEL;
  const language = opts.language || 'en';
  let overview: string;
  let coachingTip = '';
  try {
    const text = (await opts.invoke(modelId, buildSummaryPrompt(m))).trim();
    // Split the model's prose into overview + a trailing coaching tip if present.
    const tipIdx = text.toLowerCase().lastIndexOf('tip');
    if (tipIdx > 0) {
      overview = text.slice(0, tipIdx).trim().replace(/coaching\s*$/i, '').trim();
      coachingTip = text.slice(tipIdx).replace(/^tip[:\s-]*/i, '').trim();
    } else {
      overview = text;
    }
    if (!overview) overview = fallbackOverview(m);
  } catch {
    overview = fallbackOverview(m);
  }
  const goalSentences = (m.goals || []).map((g) => {
    const who = g.team_code === 'home' ? m.home_team_name : m.away_team_name;
    const t = typeof g.game_time === 'number' ? ` at ${Math.round(g.game_time)}s` : '';
    return `${who} scored${t}.`;
  });
  return { overview, goal_sentences: goalSentences, coaching_tip: coachingTip, cached: !!opts.cached, language };
}

// ---- narration ------------------------------------------------------------

export interface NarrationLine { seq: number; text: string; }
export interface NarrationResult { lines: NarrationLine[]; latestSeq: number; }

/** Append new commentary lines to an existing (append-only) narration log. */
export function appendNarration(existing: NarrationResult, newTexts: string[]): NarrationResult {
  let seq = existing.latestSeq;
  const lines = [...existing.lines];
  for (const text of newTexts) {
    seq += 1;
    lines.push({ seq, text });
  }
  return { lines, latestSeq: seq };
}

export function emptyNarration(): NarrationResult {
  return { lines: [], latestSeq: 0 };
}

/** Prompt for goal/event commentary lines from the match's goal events. */
export function buildNarrationPrompt(m: MatchForSummary): string {
  const goals = (m.goals || [])
    .map((g) => `${g.team_code === 'home' ? m.home_team_name : m.away_team_name} at ${Math.round(g.game_time ?? 0)}s`)
    .join('; ');
  return [
    `Write one short, punchy commentary line per goal in this match, in order.`,
    `Goals: ${goals || 'none'}.`,
    `Final score ${m.home_team_name} ${m.result.home_score}-${m.result.away_score} ${m.away_team_name}.`,
    `Return one line per goal, no numbering.`,
  ].join('\n');
}

// ---- coach chat -----------------------------------------------------------

export interface CoachChatLine { seq: number; from: string; text: string; ts: string; }

/** Validate + normalise a coach-chat message the player is sending. */
export function validateCoachMessage(text: unknown): { ok: boolean; text?: string; error?: string } {
  if (typeof text !== 'string' || text.trim().length === 0) {
    return { ok: false, error: 'message text is required' };
  }
  if (text.length > 280) return { ok: false, error: 'message must be <= 280 characters' };
  return { ok: true, text: text.trim() };
}

/** Append a coach-chat line to the thread (append-only, sequence-numbered). */
export function appendCoachChat(
  chat: CoachChatLine[], from: string, text: string, now: () => string = () => new Date().toISOString(),
): CoachChatLine[] {
  const seq = (chat[chat.length - 1]?.seq ?? 0) + 1;
  return [...chat, { seq, from, text, ts: now() }];
}

/**
 * The teamChat payload shape the engine delivers to agents next tick
 * (engine agent_payload.add_coach_chat). One coach line → the array the agent
 * reads on its team's `teamChat`.
 */
export function toTeamChatLine(line: CoachChatLine): Record<string, unknown> {
  return { seq: line.seq, from: line.from, text: line.text, ts: line.ts };
}

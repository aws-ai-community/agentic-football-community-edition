/**
 * Task 10A — standalone API client for the Agentic Football CE backend.
 *
 * Wraps OUR API (Sections 5/6/7/10) at the configured `/api/v1` base. It has
 * ZERO dependency on the upstream site/bundle/endpoints — it only talks to the
 * CE stack. Auth is a Bearer token: a Cognito access token (admin) or a
 * team-code session token (player). The token is injected per call so the same
 * client serves both tiers.
 */

import { getConfig, loadConfig } from '../config';

/**
 * Resolve the API base URL, loading runtime config if it isn't cached yet.
 *
 * `getConfig()` is synchronous and returns null until `loadConfig()` has
 * resolved. If a component fires an API call before that (e.g. right after an
 * in-app team-code login, before AuthProvider's config fetch is cached), a
 * null base collapsed the URL to a root-relative path like `/teams/mine`,
 * which CloudFront answers with the SPA's index.html — surfacing as the
 * confusing "Unexpected token '<' ... is not valid JSON". Awaiting the config
 * here guarantees an absolute API URL for every request.
 */
async function base(): Promise<string> {
  const cached = getConfig();
  if (cached) return cached.API.REST.RestApi.endpoint ?? '';
  const cfg = await loadConfig();
  return cfg.API.REST.RestApi.endpoint ?? '';
}

export class ApiError extends Error {
  status: number;
  body: any;
  constructor(message: string, status: number, body?: any) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.body = body;
  }
}

async function request<T>(
  method: string, path: string, opts: { token?: string; body?: unknown } = {},
): Promise<T> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  if (opts.token) headers.Authorization = `Bearer ${opts.token}`;
  const res = await fetch(`${await base()}${path}`, {
    method, headers,
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  });
  const text = await res.text();
  // Guard against a non-JSON body (e.g. CloudFront serving index.html for an
  // API path). Report it clearly instead of throwing a cryptic JSON syntax
  // error like "Unexpected token '<'".
  const looksHtml = /^\s*</.test(text);
  let parsed: any = null;
  if (text && !looksHtml) {
    try { parsed = JSON.parse(text); }
    catch { throw new ApiError(`Malformed response from ${method} ${path}`, res.status, text.slice(0, 200)); }
  }
  if (looksHtml) {
    throw new ApiError(
      `${method} ${path} did not reach the API (got an HTML page). Please retry — this is usually a transient network/CDN issue.`,
      res.status || 502, text.slice(0, 200),
    );
  }
  if (!res.ok) {
    throw new ApiError(parsed?.error || parsed?.message || `${method} ${path} failed (${res.status})`, res.status, parsed);
  }
  return parsed as T;
}

// ---- types (mirror the backend shapes) -----------------------------------
export interface Team {
  team_id: string; team_code?: string; name: string; formation: string;
  coach_name: string | null; coach_appearance: string | null; kit_id: number | null;
  colors: { primary: string; secondary: string } | null;
  gk_colors: { primary: string; secondary: string } | null;
  icon_url: string | null; tournament_id: string | null;
}
export interface Agent {
  id: string; teamId: string; name: string; position: number;
  agentArn: string | null;
  character: string | null; skin_color: string | null;   // player appearance (renderer)
  lastFitnessStatus: string | null; lastFitnessAt: string | null; lastFitnessError: string | null;
}

export interface CharacterOption {
  value: string;          // the game's real `character` id (e.g. 'F_AfricaHair')
  /** A11y label only — the UI shows the sprite image, never this text. */
  ariaLabel: string;
  gender: 'M' | 'F';
  /** The default skin tone; editable. */
  defaultSkin: string;
}

/**
 * Player appearance catalogue — the 6 characters. The picker shows
 * each one's sprite (see RealAvatar: diffuse × mask composited with the
 * team kit + chosen skin tone) and NO text labels, so there's no terminology to
 * get wrong. The game lets a player freely combine any `character` with
 * any `skin_color`; kit colours
 * are team-level (outfield `colors` + keeper `gk_colors`). `defaultSkin` just
 * seeds a sensible starting tone per character. This is the full set the engine
 * can render — the backend accepts any id matching /^[MF]_[A-Za-z]+$/.
 */
export const CHARACTER_OPTIONS: CharacterOption[] = [
  { value: 'M_AsiaHair', ariaLabel: 'Character 1', gender: 'M', defaultSkin: '#DEA894' },
  { value: 'M_BlondHair', ariaLabel: 'Character 2', gender: 'M', defaultSkin: '#F8D1B5' },
  { value: 'M_BaldHair', ariaLabel: 'Character 3', gender: 'M', defaultSkin: '#C68642' },
  { value: 'F_AfricaHair', ariaLabel: 'Character 4', gender: 'F', defaultSkin: '#6C381B' },
  { value: 'F_BrownHair', ariaLabel: 'Character 5', gender: 'F', defaultSkin: '#F8D1B5' },
  { value: 'F_RedHair', ariaLabel: 'Character 6', gender: 'F', defaultSkin: '#F1C9A5' },
];

/** Editable skin-tone palette (any #hex is valid on the backend). Images/swatches only — no labels. */
export const SKIN_TONE_OPTIONS: string[] = ['#F8D1B5', '#DEA894', '#C68642', '#8D5524', '#6C381B'];

/**
 * The coach portraits, kept
 * totally separate from players. Shown as portrait images only — no labels.
 * `value` is the game's `coach_appearance` id (Gender_Color).
 */
export const COACH_APPEARANCE_OPTIONS: { value: string; ariaLabel: string }[] = [
  { value: 'Male_Yellow', ariaLabel: 'Coach 1' },
  { value: 'Male_White', ariaLabel: 'Coach 2' },
  { value: 'Female_Yellow', ariaLabel: 'Coach 3' },
  { value: 'Female_White', ariaLabel: 'Coach 4' },
  { value: 'Female_Brown', ariaLabel: 'Coach 5' },
];
export interface TeamDetail extends Team {
  agents: Agent[];
  readiness: { playable: boolean; missing: number[]; invalid: number[] };
}
export interface FitnessResult {
  success: boolean; responseTimeMs: number; iamOk: boolean;
  runtimeStatus: string; runtimeVersion: string; endpointCount: number;
}
/** Recent AgentCore usage for one slot (null => not available). */
export interface AgentMetrics {
  invocations: number | null;
  avgLatencyMs: number | null;
  tokens: number | null;
  windowHours: number;
}
export interface SessionState {
  status: 'starting' | 'in_progress' | 'completed' | 'failed' | 'cancelled';
  match_id: string; result?: { home_score: number; away_score: number }; error?: string;
}
export interface StandingRow {
  rank: number; team_id: string; team_name: string; icon_url?: string;
  matches_played: number; wins: number; draws: number; losses: number;
  goals_scored: number; goals_conceded: number; goal_difference: number; points: number;
}

export interface MatchHistoryItem {
  match_id: string; status: string;
  home_team_name: string; away_team_name: string;
  result?: { home_score: number; away_score: number };
  winner?: string; is_practice?: boolean; tournament_id?: string; created_at?: string;
}

/** A match row for the admin standings editor (A4). */
export interface AdminMatch {
  match_id: string;
  home_team_name: string;
  away_team_name: string;
  status: string;
  result?: { home_score: number; away_score: number };
  is_practice?: boolean;
  created_at?: string;
}

export interface TournamentSummary {
  tournament_id: string;
  name: string;
  status: string;
  event_code: string;
  public_slug: string | null;
  created_at?: string;
}

export type BotKey = 'balanced' | 'aggressive' | 'defensive';

// ---- team & agents (Section 5) -------------------------------------------
export const afApi = {
  listMyTeams: (token: string) =>
    request<{ items: Team[] }>('GET', '/teams/mine', { token }),
  createTeam: (token: string, body: Partial<Team>) =>
    request<Team>('POST', '/teams', { token, body }),
  getTeam: (token: string, teamId: string) =>
    request<TeamDetail>('GET', `/teams/${teamId}`, { token }),
  editTeam: (token: string, teamId: string, body: Partial<Team>) =>
    request<Team>('PUT', `/teams/${teamId}`, { token, body }),
  listAgents: (token: string, teamId: string) =>
    request<Agent[]>('GET', `/agents?teamId=${encodeURIComponent(teamId)}`, { token }),
  // The backend locates the slot by {teamId, position} in the body; the path
  // {agentId} is not used to key the write, so a stable "slot" segment is fine.
  setAgentSlot: (token: string, teamId: string, position: number, agentArn: string | null) =>
    request<Agent>('PUT', `/agents/${teamId}-${position}`, { token, body: { teamId, position, agentArn } }),
  // Update a player's display name and/or appearance (character + skin_color).
  // Any subset may be sent; the backend locates the slot by {teamId, position}.
  updateAgent: (
    token: string, teamId: string, position: number,
    patch: { name?: string; character?: string | null; skin_color?: string | null },
  ) =>
    request<Agent>('PUT', `/agents/${teamId}-${position}`, { token, body: { teamId, position, ...patch } }),
  fitnessTest: (token: string, teamId: string, position: number) =>
    request<FitnessResult>('POST', `/agents/${teamId}-${position}/test`, { token, body: { teamId, position } }),
  // P3: recent AgentCore usage metrics for one slot (nulls => "n/a").
  agentMetrics: (token: string, teamId: string, position: number) =>
    request<AgentMetrics>(
      'GET',
      `/agents/${teamId}-${position}/metrics?teamId=${encodeURIComponent(teamId)}&position=${position}`,
      { token }),

  // ---- matches (Section 7) -----------------------------------------------
  startPracticeMatch: (token: string, teamId: string, awayBotKey: BotKey) =>
    request<{ match_id: string; session_id: string; status: string }>(
      'POST', '/practice-matches', { token, body: { team_id: teamId, away_bot_key: awayBotKey } }),
  getSession: (token: string, sessionId: string) =>
    request<SessionState>('GET', `/sessions/${sessionId}`, { token }),
  listMatches: (token: string) =>
    request<{ items: MatchHistoryItem[] }>('GET', '/matches', { token }),
  // Launch the on-demand Game Hub for a match (G2) and get its wss:// URL. The
  // task self-terminates when idle; the call is idempotent (reuses a live task).
  // `ready` is true only when the shared hub's endpoint is registered + fresh
  // (i.e. it can accept a WebSocket NOW). The Fargate hub cold-starts slower
  // (~25-30s) than the Unity client's internal retry window, so callers must
  // poll this until `ready` before booting the viewer (see hubUrlFor).
  startHub: (token: string, matchId: string) =>
    request<{ url: string; launched?: boolean; reused?: boolean; ready?: boolean }>(
      'POST', `/matches/${matchId}/hub`, { token }),
  // Ground-truth per-tick agent replies for a match (Req 10.1); owner-scoped.
  getRawReplies: (token: string, matchId: string) =>
    request<{ match_id: string; ticks: { tick: number; players: any[] }[] }>(
      'GET', `/matches/${matchId}/raw-replies`, { token }),

  // ---- narration / summary / coach-chat (Section 10.3) -------------------
  getSummary: (token: string, matchId: string, model?: string) =>
    request<any>('GET', `/matches/${matchId}/summary${model ? `?model=${encodeURIComponent(model)}` : ''}`, { token }),
  getNarration: (token: string, matchId: string) =>
    request<{ lines: { seq: number; text: string }[]; latestSeq: number }>(
      'GET', `/matches/${matchId}/narration`, { token }),
  getCoachChat: (token: string, matchId: string) =>
    request<{ chat: any[] }>('GET', `/matches/${matchId}/coach-chat`, { token }),
  postCoachChat: (token: string, matchId: string, text: string) =>
    request<{ chat: any[] }>('POST', `/matches/${matchId}/coach-chat`, { token, body: { text } }),
  listModels: (token: string) =>
    request<{ default: string; premium: string[]; cost_note: string }>('GET', '/narration/models', { token }),

  // ---- tournaments / standings (Section 10.1/10.2) -----------------------
  standings: (tournamentId: string) =>
    request<{ tournament_id: string; items: StandingRow[] }>('GET', `/tournaments/${tournamentId}/standings`),
  // Public leaderboard by shareable slug (the /e/{slug} link) — no auth.
  standingsBySlug: (slug: string) =>
    request<{ tournament_id: string; name: string; status: string; items: StandingRow[] }>(
      'GET', `/tournaments/by-slug/${encodeURIComponent(slug)}/standings`),
  // admin (Cognito token)
  listTournaments: (token: string) =>
    request<{ items: TournamentSummary[] }>('GET', '/admin/tournaments', { token }),
  // A4 — admin standings management: list a tournament's matches + void/correct.
  adminListMatches: (token: string, tournamentId: string) =>
    request<{ tournament_id: string; items: AdminMatch[] }>(
      'GET', `/admin/tournaments/${tournamentId}/matches`, { token }),
  adminVoidMatch: (token: string, matchId: string) =>
    request<{ match_id: string; status: string; standings: StandingRow[] }>(
      'POST', `/admin/matches/${matchId}/void`, { token }),
  adminCorrectMatch: (token: string, matchId: string, home_score: number, away_score: number) =>
    request<{ match_id: string; result: { home_score: number; away_score: number }; standings: StandingRow[] }>(
      'POST', `/admin/matches/${matchId}/result`, { token, body: { home_score, away_score } }),
  createTournament: (token: string, body: any) =>
    request<any>('POST', '/admin/tournaments', { token, body }),
  setTournamentStatus: (token: string, id: string, status: string) =>
    request<any>('PUT', `/admin/tournaments/${id}/status`, { token, body: { status } }),
  tournamentPublicLink: (token: string, id: string) =>
    request<{ slug: string; url: string }>('POST', `/admin/tournaments/${id}/public-link`, { token }),
  mintTeamCode: (token: string, id: string, name?: string) =>
    request<{ team_id: string; team_code: string; name: string }>(
      'POST', `/admin/tournaments/${id}/team-codes`, { token, body: { name } }),
  // Bulk mint (A2): auto-names `count` teams and returns all of them.
  mintTeamCodesBulk: (token: string, id: string, count: number) =>
    request<{ tournament_id: string; items: { team_id: string; team_code: string; name: string }[] }>(
      'POST', `/admin/tournaments/${id}/team-codes`, { token, body: { count } }),
  listTeamCodes: (token: string, id: string) =>
    request<{ items: { team_id: string; name: string; team_code: string }[] }>(
      'GET', `/admin/tournaments/${id}/team-codes`, { token }),

  // player registration + login are unauthenticated (the code is the secret)
  register: (eventCode: string, teamName: string) =>
    request<{ team_id: string; team_code: string; tournament_id: string; name: string }>(
      'POST', '/tournaments/register', { body: { event_code: eventCode, team_name: teamName } }),
  login: (teamCode: string) =>
    request<{ token: string; team: Team }>('POST', '/teams/login', { body: { team_code: teamCode } }),
};

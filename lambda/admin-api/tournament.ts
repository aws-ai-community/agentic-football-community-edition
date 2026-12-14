/**
 * Task 10.1 — tournament lifecycle + registration helpers (pure, testable).
 *
 * Lifecycle (Req 9.1.4): draft → registration → in_progress → completed → archived.
 * Transitions are forward-only along that chain (archived is terminal); an
 * invalid jump is rejected. A tournament exposes an `event_code` for team
 * registration (Req 9.1.2) and a shareable public leaderboard slug (Req 9.1.3).
 *
 * Kept free of AWS so the state machine + slug logic unit-test offline; the
 * handler (admin-api/index.ts, team-api registration) wires these to DynamoDB.
 */

import { randomBytes } from 'crypto';

export const TOURNAMENT_STATES = [
  'draft', 'registration', 'in_progress', 'completed', 'archived',
] as const;
export type TournamentState = typeof TOURNAMENT_STATES[number];

// Allowed forward transitions. A tournament may also be archived from most live
// states (an admin can archive early). Backward moves are rejected.
const ALLOWED: Record<TournamentState, TournamentState[]> = {
  draft: ['registration', 'archived'],
  registration: ['in_progress', 'archived'],
  in_progress: ['completed', 'archived'],
  completed: ['archived'],
  archived: [],
};

export function isValidTransition(from: TournamentState, to: TournamentState): boolean {
  if (!TOURNAMENT_STATES.includes(to)) return false;
  return (ALLOWED[from] ?? []).includes(to);
}

/** Registration is open only while a tournament is in the `registration` state. */
export function registrationOpen(status: string): boolean {
  return status === 'registration';
}

/** Player logins scoped to a tournament are refused once it is archived (Req 9.1.4). */
export function loginRefused(status: string): boolean {
  return status === 'archived';
}

/** 8-char event code (no ambiguous chars) used for team registration. */
export function genEventCode(): string {
  const chars = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
  const bytes = randomBytes(8);
  return Array.from(bytes, (b) => chars[b % chars.length]).join('');
}

/** URL-safe public leaderboard slug (Req 9.1.3), analogous to the original. */
export function genPublicSlug(len = 16): string {
  const chars = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789';
  const bytes = randomBytes(len);
  return Array.from(bytes, (b) => chars[b % chars.length]).join('');
}

/**
 * Build the shareable public leaderboard link (Req 9.1.3).
 * `baseUrl` is the site origin (e.g. the CloudFront URL); when provided the URL
 * is absolute + shareable. Falls back to a relative path if unset.
 */
export function publicLink(slug: string, baseUrl?: string): { slug: string; url: string } {
  const origin = (baseUrl || '').replace(/\/+$/, '');   // trim trailing slashes
  return { slug, url: `${origin}/e/${slug}/` };
}

export interface TournamentInput {
  name?: unknown;
  max_teams?: unknown;
  min_players_per_team?: unknown;
  start_date?: unknown;
  start_time?: unknown;
  end_date?: unknown;
  end_time?: unknown;
  format?: unknown;
}

export function validateTournamentInput(
  body: TournamentInput,
): { ok: boolean; error?: string; value?: any } {
  if (!body || typeof body.name !== 'string' || body.name.trim().length === 0) {
    return { ok: false, error: 'name is required' };
  }
  const maxTeams = body.max_teams ?? 80;
  if (!Number.isInteger(maxTeams) || (maxTeams as number) < 2) {
    return { ok: false, error: 'max_teams must be an integer >= 2' };
  }
  const minPlayers = body.min_players_per_team ?? 1;
  if (!Number.isInteger(minPlayers) || (minPlayers as number) < 1) {
    return { ok: false, error: 'min_players_per_team must be an integer >= 1' };
  }
  return {
    ok: true,
    value: {
      name: (body.name as string).trim(),
      game_id: 'soccer',
      max_teams: maxTeams,
      min_players_per_team: minPlayers,
      start_date: body.start_date ?? null,
      start_time: body.start_time ?? null,
      end_date: body.end_date ?? null,
      end_time: body.end_time ?? null,
      format: (body.format as string) ?? 'open_play',
    },
  };
}

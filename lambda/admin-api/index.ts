/**
 * Task 6.1 + 10.1 — admin tournament/admin API.
 *
 * All mutations require the caller to be in the Cognito `admin` group
 * (Req 1.6 / 9.1.5). Non-admins (including team-code players) are refused.
 *
 *   POST /admin/tournaments                     create a tournament
 *   PUT  /admin/tournaments/{id}/status         advance lifecycle state
 *   POST /admin/tournaments/{id}/public-link     mint/return the public slug
 *   POST /admin/tournaments/{id}/reset           season reset (standings+matches)
 *
 * The player-facing registration endpoint (join via event_code) lives in the
 * team API — it is NOT admin-gated. Standings recompute (Task 10.2) is called by
 * the Match Runner on completion.
 */

import type { APIGatewayProxyEvent, APIGatewayProxyResult } from 'aws-lambda';
import { DynamoDBClient } from '@aws-sdk/client-dynamodb';
import { DynamoDBDocumentClient, GetCommand, PutCommand, UpdateCommand, QueryCommand, ScanCommand } from '@aws-sdk/lib-dynamodb';
import { randomUUID } from 'crypto';

import { requireAdmin } from '../auth/principal';
import {
  validateTournamentInput, genEventCode, genPublicSlug, publicLink,
  isValidTransition, type TournamentState,
} from './tournament';
import { generateTeamNames } from './team-names';

// Re-export so existing callers/tests keep importing it from here.
export { validateTournamentInput };

const doc = DynamoDBDocumentClient.from(new DynamoDBClient({}));
const TOURNAMENTS_TABLE = process.env.TOURNAMENTS_TABLE as string;
const PUBLIC_BASE_URL = process.env.PUBLIC_BASE_URL || '';   // CloudFront origin for shareable links
const TEAMS_TABLE = process.env.TEAMS_TABLE as string;
const AGENTS_TABLE = process.env.AGENTS_TABLE as string;
const TOURNAMENT_INDEX = process.env.TEAMS_TOURNAMENT_INDEX || 'tournament_id-index';
const POSITION_LABELS: Record<number, string> = { 0: 'GK', 1: 'DEF', 2: 'MID', 3: 'FWD1', 4: 'FWD2' };

function genTeamCode(): string {
  return Array.from({ length: 32 }, () =>
    Math.floor(Math.random() * 16).toString(16).toUpperCase()).join('');
}

const headers = {
  'Content-Type': 'application/json',
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Headers': 'Content-Type,Authorization',
};
const json = (statusCode: number, body: unknown): APIGatewayProxyResult => ({
  statusCode, headers, body: JSON.stringify(body),
});

async function getTournament(id: string): Promise<any | null> {
  const r = await doc.send(new GetCommand({ TableName: TOURNAMENTS_TABLE, Key: { tournament_id: id } }));
  return r.Item ?? null;
}

/** List all tournaments (admin dashboard). Small table — a scan is fine. */
async function handleListTournaments() {
  const r = await doc.send(new ScanCommand({ TableName: TOURNAMENTS_TABLE }));
  const items = ((r.Items as any[]) ?? [])
    .map((t) => ({
      tournament_id: t.tournament_id,
      name: t.name,
      status: t.status,
      event_code: t.event_code,
      public_slug: t.public_slug ?? null,
      created_at: t.created_at,
    }))
    .sort((a, b) => String(b.created_at ?? '').localeCompare(String(a.created_at ?? '')));
  return json(200, { items });
}

async function handleCreateTournament(event: APIGatewayProxyEvent, adminId: string) {
  let body: any;
  try { body = JSON.parse(event.body || '{}'); } catch { return json(400, { error: 'invalid JSON' }); }
  const v = validateTournamentInput(body);
  if (!v.ok) return json(400, { error: v.error });

  const now = new Date().toISOString();
  const tournament = {
    tournament_id: randomUUID(),
    ...v.value,
    status: 'registration',
    event_code: genEventCode(),
    public_slug: null,
    created_by: adminId,
    created_at: now,
    updated_at: now,
  };
  await doc.send(new PutCommand({ TableName: TOURNAMENTS_TABLE, Item: tournament }));
  return json(201, tournament);
}

async function handleTransition(id: string, event: APIGatewayProxyEvent) {
  let body: any;
  try { body = JSON.parse(event.body || '{}'); } catch { return json(400, { error: 'invalid JSON' }); }
  const to = body.status as TournamentState;
  const t = await getTournament(id);
  if (!t) return json(404, { error: 'tournament not found' });
  if (!isValidTransition(t.status, to)) {
    return json(409, { error: `invalid transition ${t.status} -> ${to}` });
  }
  const now = new Date().toISOString();
  const r = await doc.send(new UpdateCommand({
    TableName: TOURNAMENTS_TABLE, Key: { tournament_id: id },
    UpdateExpression: 'SET #s = :s, updated_at = :u',
    ExpressionAttributeNames: { '#s': 'status' },
    ExpressionAttributeValues: { ':s': to, ':u': now },
    ReturnValues: 'ALL_NEW',
  }));
  return json(200, r.Attributes);
}

async function handlePublicLink(id: string) {
  const t = await getTournament(id);
  if (!t) return json(404, { error: 'tournament not found' });
  let slug = t.public_slug;
  if (!slug) {
    slug = genPublicSlug();
    await doc.send(new UpdateCommand({
      TableName: TOURNAMENTS_TABLE, Key: { tournament_id: id },
      UpdateExpression: 'SET public_slug = :p, updated_at = :u',
      ExpressionAttributeValues: { ':p': slug, ':u': new Date().toISOString() },
    }));
  }
  return json(200, publicLink(slug, PUBLIC_BASE_URL));
}

/**
 * Task 10A.4 / Req 9.1.2 — admin mints a team code for a tournament (setting up
 * a game). Creates a tournament-scoped team + 5 empty agent slots and returns
 * the team_code the player will log in with.
 */
/** Create one tournament-scoped team (+ its 5 empty agent slots). */
async function createTeam(tournamentId: string, adminId: string, name: string) {
  const now = new Date().toISOString();
  const teamId = randomUUID();
  const teamCode = genTeamCode();
  await doc.send(new PutCommand({
    TableName: TEAMS_TABLE,
    Item: {
      team_id: teamId, owner_id: teamId, team_code: teamCode, name,
      formation: '1-2-1', tournament_id: tournamentId, created_by_admin: adminId,
      coach_name: null, coach_appearance: null, kit_id: null,
      colors: null, gk_colors: null, icon_url: null,
      created_at: now, updated_at: now,
    },
  }));
  for (let pos = 0; pos < 5; pos++) {
    await doc.send(new PutCommand({
      TableName: AGENTS_TABLE,
      Item: {
        team_id: teamId, position: pos, id: randomUUID(),
        name: `${POSITION_LABELS[pos]} 1`, agentArn: null,
        lastFitnessStatus: null, lastFitnessAt: null, lastFitnessError: null, lastFitnessArn: null,
        system_prompt: null, model_id: null, createdAt: now, updatedAt: now,
      },
    }));
  }
  return { team_id: teamId, team_code: teamCode, name, tournament_id: tournamentId };
}

/**
 * Task 10A.4 / Req 9.1.2 (+ A2 bulk) — admin mints team code(s) for a
 * tournament. With `count > 1`, auto-generates `count` distinct friendly team
 * names (avoiding names already in this tournament) and mints a code for each.
 * With a single `name` (or none), behaves as before (one team).
 */
async function handleMintTeamCode(id: string, adminId: string, event: APIGatewayProxyEvent) {
  const t = await getTournament(id);
  if (!t) return json(404, { error: 'tournament not found' });
  let body: any = {};
  try { body = JSON.parse(event.body || '{}'); } catch { /* name/count optional */ }

  const rawCount = Number(body.count);
  const count = Number.isFinite(rawCount) ? Math.max(1, Math.min(50, Math.floor(rawCount))) : 1;

  // Bulk: auto-name, avoiding collisions with existing teams in this tournament.
  if (count > 1) {
    const existing = await doc.send(new QueryCommand({
      TableName: TEAMS_TABLE, IndexName: TOURNAMENT_INDEX,
      KeyConditionExpression: 'tournament_id = :t',
      ExpressionAttributeValues: { ':t': id },
    }));
    const usedNames = ((existing.Items as any[]) ?? []).map((tm) => String(tm.name ?? ''));
    const names = generateTeamNames(count, usedNames);
    const items = [];
    for (const name of names) items.push(await createTeam(id, adminId, name));
    return json(201, { tournament_id: id, items });
  }

  // Single: explicit name or default.
  const name = typeof body.name === 'string' && body.name.trim() ? body.name.trim().slice(0, 50) : 'New Team';
  const team = await createTeam(id, adminId, name);
  return json(201, team);
}

/** Task 10A.4 — list the team codes minted for a tournament. */
async function handleListTeamCodes(id: string) {
  const r = await doc.send(new QueryCommand({
    TableName: TEAMS_TABLE, IndexName: TOURNAMENT_INDEX,
    KeyConditionExpression: 'tournament_id = :t',
    ExpressionAttributeValues: { ':t': id },
  }));
  const items = ((r.Items as any[]) ?? []).map((tm) => ({
    team_id: tm.team_id, name: tm.name, team_code: tm.team_code, created_at: tm.created_at,
  }));
  return json(200, { tournament_id: id, items });
}

export const handler = async (event: APIGatewayProxyEvent): Promise<APIGatewayProxyResult> => {
  // Admin gate (Req 1.6 / 9.1.5) — applies to every route in this API.
  const gate = requireAdmin(event as any);
  if (!gate.ok) return json(gate.statusCode, { error: gate.error });

  const method = event.httpMethod;
  const resource = event.resource || event.path || '';
  const id = event.pathParameters?.tournamentId as string;

  try {
    if (method === 'GET' && resource.endsWith('/admin/tournaments')) {
      return await handleListTournaments();
    }
    if (method === 'POST' && resource.endsWith('/admin/tournaments')) {
      return await handleCreateTournament(event, gate.principal.ownerId!);
    }
    if (method === 'PUT' && resource.endsWith('/admin/tournaments/{tournamentId}/status')) {
      return await handleTransition(id, event);
    }
    if (method === 'POST' && resource.endsWith('/admin/tournaments/{tournamentId}/public-link')) {
      return await handlePublicLink(id);
    }
    if (method === 'POST' && resource.endsWith('/admin/tournaments/{tournamentId}/team-codes')) {
      return await handleMintTeamCode(id, gate.principal.ownerId!, event);
    }
    if (method === 'GET' && resource.endsWith('/admin/tournaments/{tournamentId}/team-codes')) {
      return await handleListTeamCodes(id);
    }
    return json(404, { error: 'not found' });
  } catch (err) {
    return json(500, { error: 'internal error', detail: String(err).slice(0, 200) });
  }
};

/**
 * Task 6.2 — team-code player login.
 *
 *   POST /teams/login   { "team_code": "<CODE>" }
 *
 * Verifies the code against af-teams (team_code GSI), refuses if the team's
 * tournament is archived (Req 9.1.4 — "Tournament has been archived"), then
 * mints a short-lived HMAC session token carrying {team_id, owner_id}. The
 * client sends it as `Authorization: Bearer <token>` on player routes, where the
 * Lambda authorizer (authorizer/index.ts) verifies it and injects the scope.
 *
 * This is an UNAUTHENTICATED endpoint (the code is the login secret), so it is
 * NOT behind the Cognito authorizer.
 */

import type { APIGatewayProxyEvent, APIGatewayProxyResult } from 'aws-lambda';
import { DynamoDBClient } from '@aws-sdk/client-dynamodb';
import { DynamoDBDocumentClient, QueryCommand, GetCommand, PutCommand, ScanCommand } from '@aws-sdk/lib-dynamodb';
import { randomUUID } from 'crypto';

import { mintSessionToken } from '../auth/session-token';
import { registrationOpen } from '../admin-api/tournament';

const doc = DynamoDBDocumentClient.from(new DynamoDBClient({}));
const TEAMS_TABLE = process.env.TEAMS_TABLE as string;
const AGENTS_TABLE = process.env.AGENTS_TABLE as string;
const TOURNAMENTS_TABLE = process.env.TOURNAMENTS_TABLE as string;
const TEAM_CODE_INDEX = process.env.TEAMS_CODE_INDEX || 'team_code-index';
const EVENT_CODE_INDEX = process.env.TOURNAMENTS_EVENT_INDEX || 'event_code-index';
const SESSION_SECRET = process.env.SESSION_SECRET as string;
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

/** Look up a team by its login code (team_code GSI). */
async function findTeamByCode(code: string): Promise<any | null> {
  const r = await doc.send(new QueryCommand({
    TableName: TEAMS_TABLE,
    IndexName: TEAM_CODE_INDEX,
    KeyConditionExpression: 'team_code = :c',
    ExpressionAttributeValues: { ':c': code },
    Limit: 1,
  }));
  return (r.Items && r.Items[0]) || null;
}

async function tournamentIsArchived(tournamentId: string | null): Promise<boolean> {
  if (!tournamentId) return false;   // a team not in a tournament can still log in
  const r = await doc.send(new GetCommand({
    TableName: TOURNAMENTS_TABLE, Key: { tournament_id: tournamentId },
  }));
  return r.Item?.status === 'archived';
}

async function findTournamentByEventCode(code: string): Promise<any | null> {
  const r = await doc.send(new QueryCommand({
    TableName: TOURNAMENTS_TABLE,
    IndexName: EVENT_CODE_INDEX,
    KeyConditionExpression: 'event_code = :c',
    ExpressionAttributeValues: { ':c': code },
    Limit: 1,
  }));
  return (r.Items && r.Items[0]) || null;
}

async function handleLogin(event: APIGatewayProxyEvent): Promise<APIGatewayProxyResult> {
  let body: any;
  try { body = JSON.parse(event.body || '{}'); } catch { return json(400, { error: 'invalid JSON' }); }

  const code = typeof body.team_code === 'string' ? body.team_code.trim() : '';
  if (!code) return json(400, { error: 'team_code is required' });

  const team = await findTeamByCode(code);
  // Do not reveal whether a code exists — same message for unknown codes.
  if (!team) return json(401, { error: 'INVALID_CODE', message: 'Invalid team code' });

  if (await tournamentIsArchived(team.tournament_id ?? null)) {
    // Mirror the original's behaviour (Req 9.1.4).
    return json(403, { error: 'FORBIDDEN', message: 'Tournament has been archived' });
  }

  const token = mintSessionToken(
    { team_id: team.team_id, owner_id: team.owner_id, tournament_id: team.tournament_id ?? null },
    SESSION_SECRET,
  );
  return json(200, {
    token,
    team: { team_id: team.team_id, name: team.name, formation: team.formation },
  });
}

/**
 * Task 10.1 / Req 9.1.2 — register a team into a tournament via its event_code.
 * Creates the team (scoped to the tournament) + its 5 empty agent slots and
 * issues a fresh team code the player then logs in with.
 */
async function handleRegister(event: APIGatewayProxyEvent): Promise<APIGatewayProxyResult> {
  let body: any;
  try { body = JSON.parse(event.body || '{}'); } catch { return json(400, { error: 'invalid JSON' }); }

  const eventCode = typeof body.event_code === 'string' ? body.event_code.trim() : '';
  const teamName = typeof body.team_name === 'string' ? body.team_name.trim() : '';
  if (!eventCode) return json(400, { error: 'event_code is required' });
  if (!teamName || teamName.length > 50) return json(400, { error: 'team_name must be 1–50 characters' });

  const tournament = await findTournamentByEventCode(eventCode);
  if (!tournament) return json(404, { error: 'INVALID_EVENT_CODE', message: 'No tournament for that event code' });
  if (!registrationOpen(tournament.status)) {
    return json(403, { error: 'REGISTRATION_CLOSED', message: 'Registration is not open for this tournament' });
  }

  const now = new Date().toISOString();
  const teamId = randomUUID();
  const teamCode = genTeamCode();
  // owner_id: the registering identity if provided, else the team itself (self-owned).
  const ownerId = typeof body.owner_id === 'string' && body.owner_id ? body.owner_id : teamId;

  await doc.send(new PutCommand({
    TableName: TEAMS_TABLE,
    Item: {
      team_id: teamId, owner_id: ownerId, team_code: teamCode, name: teamName,
      formation: '1-2-1', tournament_id: tournament.tournament_id,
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

  return json(201, {
    team_id: teamId,
    team_code: teamCode,        // the login secret the player will use
    tournament_id: tournament.tournament_id,
    name: teamName,
  });
}

const STANDINGS_TABLE = process.env.STANDINGS_TABLE as string;

async function readStandings(tournamentId: string): Promise<any[]> {
  const r = await doc.send(new QueryCommand({
    TableName: STANDINGS_TABLE,
    KeyConditionExpression: 'tournament_id = :t',
    ExpressionAttributeValues: { ':t': tournamentId },
  }));
  return ((r.Items as any[]) ?? []).sort((a, b) => (a.rank ?? 0) - (b.rank ?? 0));
}

/** Public standings read by tournament id (Req 9.3 / 9.1.3). */
async function handleStandings(tournamentId: string): Promise<APIGatewayProxyResult> {
  if (!tournamentId) return json(400, { error: 'tournament id required' });
  const items = await readStandings(tournamentId);
  return json(200, { tournament_id: tournamentId, items });
}

/**
 * Public leaderboard by shareable slug (the /e/{slug} link, Req 9.1.3).
 * Resolves the slug → tournament (the tournaments table is small; a scan is
 * fine) and returns the tournament name + ranked standings. Public, no auth.
 */
async function handleStandingsBySlug(slug: string): Promise<APIGatewayProxyResult> {
  if (!slug) return json(400, { error: 'slug required' });
  // NOTE: no `Limit` here. In DynamoDB, `Limit` caps items EXAMINED before the
  // FilterExpression runs, per Scan call — `Limit: 1` would inspect a single
  // item and return empty whenever the match isn't first, 404-ing valid links.
  // The tournaments table is small (admin-created), so a full filtered scan is
  // fine; we paginate defensively in case it ever grows past one page.
  let t: any = null;
  let lastKey: Record<string, any> | undefined;
  do {
    const r = await doc.send(new ScanCommand({
      TableName: TOURNAMENTS_TABLE,
      FilterExpression: 'public_slug = :s',
      ExpressionAttributeValues: { ':s': slug },
      ExclusiveStartKey: lastKey,
    }));
    t = (r.Items && r.Items[0]) || null;
    lastKey = r.LastEvaluatedKey as Record<string, any> | undefined;
  } while (!t && lastKey);
  if (!t) return json(404, { error: 'NOT_FOUND', message: 'No leaderboard for that link' });
  const items = await readStandings(t.tournament_id);
  return json(200, { tournament_id: t.tournament_id, name: t.name ?? '', status: t.status ?? '', items });
}

export const handler = async (event: APIGatewayProxyEvent): Promise<APIGatewayProxyResult> => {
  const method = event.httpMethod;
  const resource = event.resource || event.path || '';
  try {
    if (method === 'POST' && resource.endsWith('/tournaments/register')) {
      return await handleRegister(event);
    }
    if (method === 'GET' && resource.endsWith('/tournaments/by-slug/{slug}/standings')) {
      return await handleStandingsBySlug(event.pathParameters?.slug as string);
    }
    if (method === 'GET' && resource.endsWith('/tournaments/{tournamentId}/standings')) {
      return await handleStandings(event.pathParameters?.tournamentId as string);
    }
    // default: team-code login
    return await handleLogin(event);
  } catch (err) {
    return json(500, { error: 'internal error', detail: String(err).slice(0, 200) });
  }
};

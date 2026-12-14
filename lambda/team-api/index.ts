/**
 * Task 5.2 — team & agent management API.
 *
 * Routes (via API Gateway REST, CloudFront /api/v1/...):
 *   GET  /teams/mine            list the caller's teams (scoped to their identity)
 *   POST /teams                 create a team (5 empty agent slots + default formation)
 *   GET  /teams/{teamId}        get one team (owner only) + agents + readiness
 *   PUT  /teams/{teamId}        edit name / formation / cosmetics (owner only)
 *   GET  /agents?teamId=...     list a team's 5 agent slots (owner only)
 *   PUT  /agents/{agentId}      set/clear a slot's ARN (owner only)
 *
 * Per-owner scoping (Req 2.5): the owner id comes from the request authorizer —
 * Cognito `claims.sub` for admin users, or `authorizer.owner_id` injected by the
 * team-code Lambda authorizer (Task 6.2). One owner cannot read/write another's.
 *
 * The fitness-test route (POST /agents/{agentId}/test) is added in Task 5.3.
 */

import type { APIGatewayProxyEvent, APIGatewayProxyResult } from 'aws-lambda';
import { DynamoDBClient } from '@aws-sdk/client-dynamodb';
import {
  DynamoDBDocumentClient, GetCommand, PutCommand, QueryCommand, UpdateCommand,
} from '@aws-sdk/lib-dynamodb';
import { randomUUID } from 'crypto';

import {
  validateTeamInput, validateAgentSlot, validateAgentAppearance, teamReadiness, defaultAgentName,
  DEFAULT_FORMATION, PLAYERS_PER_TEAM, type Team, type Agent,
} from './validation';
import { runFitnessTest, type RuntimeProber, type RuntimeMetrics } from './fitness';
import { makeAwsProber } from './aws-prober';

const doc = DynamoDBDocumentClient.from(new DynamoDBClient({}));

const TEAMS_TABLE = process.env.TEAMS_TABLE as string;
const AGENTS_TABLE = process.env.AGENTS_TABLE as string;
const OWNER_INDEX = process.env.TEAMS_OWNER_INDEX || 'owner_id-index';

export const headers = {
  'Content-Type': 'application/json',
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Headers': 'Content-Type,Authorization',
};

const json = (statusCode: number, body: unknown): APIGatewayProxyResult => ({
  statusCode, headers, body: JSON.stringify(body),
});

/** Resolve the caller's owner id from the authorizer context (Req 2.5). */
export function getOwnerId(event: APIGatewayProxyEvent): string | null {
  const auth = event.requestContext?.authorizer as any;
  if (!auth) return null;
  // team-code Lambda authorizer injects owner_id; Cognito authorizer sets claims.sub
  return (auth.owner_id as string) || (auth.claims?.sub as string) || null;
}

function genTeamCode(): string {
  // 32-hex team code.
  return Array.from({ length: 32 }, () =>
    Math.floor(Math.random() * 16).toString(16).toUpperCase(),
  ).join('');
}

function newTeamRecord(ownerId: string, input: Partial<Team>): Team {
  const now = new Date().toISOString();
  return {
    team_id: randomUUID(),
    owner_id: ownerId,
    team_code: genTeamCode(),
    name: input.name!,
    formation: input.formation ?? DEFAULT_FORMATION,
    coach_name: input.coach_name ?? null,
    coach_appearance: input.coach_appearance ?? null,
    kit_id: input.kit_id ?? null,
    colors: input.colors ?? null,
    gk_colors: input.gk_colors ?? null,
    icon_url: input.icon_url ?? null,
    tournament_id: null,
    created_at: now,
    updated_at: now,
  };
}

function newAgentSlot(teamId: string, position: number): Agent {
  const now = new Date().toISOString();
  return {
    id: randomUUID(),
    teamId,
    name: defaultAgentName(position),
    position,
    agentArn: null,
    character: null,
    skin_color: null,
    lastFitnessStatus: null,
    lastFitnessAt: null,
    lastFitnessError: null,
    lastFitnessArn: null,
    system_prompt: null,
    model_id: null,
    createdAt: now,
    updatedAt: now,
  };
}

async function getTeam(teamId: string): Promise<Team | null> {
  const r = await doc.send(new GetCommand({ TableName: TEAMS_TABLE, Key: { team_id: teamId } }));
  return (r.Item as Team) ?? null;
}

async function listAgents(teamId: string): Promise<Agent[]> {
  const r = await doc.send(new QueryCommand({
    TableName: AGENTS_TABLE,
    KeyConditionExpression: 'team_id = :t',
    ExpressionAttributeValues: { ':t': teamId },
  }));
  return (r.Items as any[])?.map(agentFromItem) ?? [];
}

/** af-agents item (PK team_id, SK position) -> API Agent shape. */
function agentFromItem(item: any): Agent {
  return {
    id: item.id,
    teamId: item.team_id,
    name: item.name,
    position: item.position,
    agentArn: item.agentArn ?? null,
    character: item.character ?? null,
    skin_color: item.skin_color ?? null,
    lastFitnessStatus: item.lastFitnessStatus ?? null,
    lastFitnessAt: item.lastFitnessAt ?? null,
    lastFitnessError: item.lastFitnessError ?? null,
    lastFitnessArn: item.lastFitnessArn ?? null,
    system_prompt: item.system_prompt ?? null,
    model_id: item.model_id ?? null,
    createdAt: item.createdAt,
    updatedAt: item.updatedAt,
  };
}

function agentToItem(a: Agent) {
  return { team_id: a.teamId, ...a };
}

// ---- route handlers -------------------------------------------------------

async function handleListMine(ownerId: string): Promise<APIGatewayProxyResult> {
  const r = await doc.send(new QueryCommand({
    TableName: TEAMS_TABLE,
    IndexName: OWNER_INDEX,
    KeyConditionExpression: 'owner_id = :o',
    ExpressionAttributeValues: { ':o': ownerId },
  }));
  return json(200, { items: (r.Items as Team[]) ?? [] });
}

async function handleCreateTeam(ownerId: string, event: APIGatewayProxyEvent): Promise<APIGatewayProxyResult> {
  let body: any;
  try { body = JSON.parse(event.body || '{}'); } catch { return json(400, { error: 'invalid JSON' }); }

  const v = validateTeamInput(body, { isCreate: true });
  if (!v.ok) return json(400, { error: v.error });

  const team = newTeamRecord(ownerId, v.value!);
  await doc.send(new PutCommand({ TableName: TEAMS_TABLE, Item: team }));

  // Create the 5 empty agent slots (Req 2.1).
  for (let pos = 0; pos < PLAYERS_PER_TEAM; pos++) {
    await doc.send(new PutCommand({
      TableName: AGENTS_TABLE, Item: agentToItem(newAgentSlot(team.team_id, pos)),
    }));
  }
  return json(201, team);
}

async function handleGetTeam(ownerId: string, teamId: string): Promise<APIGatewayProxyResult> {
  const team = await getTeam(teamId);
  if (!team) return json(404, { error: 'team not found' });
  if (team.owner_id !== ownerId) return json(403, { error: 'forbidden' });   // Req 2.5
  const agents = await listAgents(teamId);
  return json(200, { ...team, agents, readiness: teamReadiness(agents) });
}

async function handleEditTeam(ownerId: string, teamId: string, event: APIGatewayProxyEvent): Promise<APIGatewayProxyResult> {
  const team = await getTeam(teamId);
  if (!team) return json(404, { error: 'team not found' });
  if (team.owner_id !== ownerId) return json(403, { error: 'forbidden' });

  let body: any;
  try { body = JSON.parse(event.body || '{}'); } catch { return json(400, { error: 'invalid JSON' }); }
  const v = validateTeamInput(body, { isCreate: false });
  if (!v.ok) return json(400, { error: v.error });

  const updates = v.value!;
  const sets: string[] = ['#u = :u'];
  const names: Record<string, string> = { '#u': 'updated_at' };
  const values: Record<string, unknown> = { ':u': new Date().toISOString() };
  for (const [k, val] of Object.entries(updates)) {
    sets.push(`#${k} = :${k}`);
    names[`#${k}`] = k;
    values[`:${k}`] = val;
  }
  const r = await doc.send(new UpdateCommand({
    TableName: TEAMS_TABLE, Key: { team_id: teamId },
    UpdateExpression: 'SET ' + sets.join(', '),
    ExpressionAttributeNames: names,
    ExpressionAttributeValues: values,
    ReturnValues: 'ALL_NEW',
  }));
  return json(200, r.Attributes);
}

async function handleListAgents(ownerId: string, event: APIGatewayProxyEvent): Promise<APIGatewayProxyResult> {
  const teamId = event.queryStringParameters?.teamId;
  if (!teamId) return json(400, { error: 'teamId query param required' });
  const team = await getTeam(teamId);
  if (!team) return json(404, { error: 'team not found' });
  if (team.owner_id !== ownerId) return json(403, { error: 'forbidden' });
  const agents = await listAgents(teamId);
  return json(200, agents.sort((a, b) => a.position - b.position));
}

async function handleUpdateAgent(ownerId: string, agentId: string, event: APIGatewayProxyEvent): Promise<APIGatewayProxyResult> {
  let body: any;
  try { body = JSON.parse(event.body || '{}'); } catch { return json(400, { error: 'invalid JSON' }); }

  // The client supplies teamId + position to locate the slot (PK/SK) it edits.
  const teamId = body.teamId;
  const team = teamId ? await getTeam(teamId) : null;
  if (!team) return json(404, { error: 'team not found' });
  if (team.owner_id !== ownerId) return json(403, { error: 'forbidden' });

  if (!Number.isInteger(body.position) || body.position < 0 || body.position > 4) {
    return json(400, { error: 'position must be an integer 0–4' });
  }

  // Build the update from whatever is present: an ARN change (validated as a
  // slot), and/or the player appearance fields (name/character/skin_color).
  const now = new Date().toISOString();
  const sets: string[] = ['#u = :u', '#id = if_not_exists(#id, :id)'];
  const names: Record<string, string> = { '#u': 'updatedAt', '#id': 'id' };
  const values: Record<string, unknown> = { ':u': now, ':id': agentId };

  if (body.agentArn !== undefined) {
    const v = validateAgentSlot(body.position, body.agentArn);
    if (!v.ok) return json(400, { error: v.error });
    sets.push('#arn = :arn');
    names['#arn'] = 'agentArn';
    values[':arn'] = v.value!.agentArn;
  }

  const appearance = validateAgentAppearance(body);
  if (!appearance.ok) return json(400, { error: appearance.error });
  for (const [k, val] of Object.entries(appearance.value!)) {
    sets.push(`#${k} = :${k}`);
    names[`#${k}`] = k;
    values[`:${k}`] = val;
  }

  const r = await doc.send(new UpdateCommand({
    TableName: AGENTS_TABLE,
    Key: { team_id: teamId, position: body.position },
    UpdateExpression: 'SET ' + sets.join(', '),
    ExpressionAttributeNames: names,
    ExpressionAttributeValues: values,
    ReturnValues: 'ALL_NEW',
  }));
  return json(200, agentFromItem(r.Attributes));
}

async function handleFitnessTest(
  ownerId: string, event: APIGatewayProxyEvent, prober: RuntimeProber,
): Promise<APIGatewayProxyResult> {
  let body: any;
  try { body = JSON.parse(event.body || '{}'); } catch { return json(400, { error: 'invalid JSON' }); }

  const teamId = body.teamId;
  const team = teamId ? await getTeam(teamId) : null;
  if (!team) return json(404, { error: 'team not found' });
  if (team.owner_id !== ownerId) return json(403, { error: 'forbidden' });   // Req 2.5

  if (!Number.isInteger(body.position) || body.position < 0 || body.position > 4) {
    return json(400, { error: 'position must be an integer 0–4' });
  }

  // Locate the slot's ARN.
  const slotItem = await doc.send(new GetCommand({
    TableName: AGENTS_TABLE, Key: { team_id: teamId, position: body.position },
  }));
  const arn = (slotItem.Item?.agentArn as string) || body.agentArn || '';
  if (!arn) return json(400, { error: 'no ARN registered for this slot' });

  const { result, last } = await runFitnessTest(arn, prober);

  // Persist the last-fitness fields on the slot (Req 2.7) — best effort.
  try {
    await doc.send(new UpdateCommand({
      TableName: AGENTS_TABLE,
      Key: { team_id: teamId, position: body.position },
      UpdateExpression:
        'SET lastFitnessStatus = :s, lastFitnessAt = :a, lastFitnessError = :e, lastFitnessArn = :arn, updatedAt = :u',
      ExpressionAttributeValues: {
        ':s': last.lastFitnessStatus, ':a': last.lastFitnessAt,
        ':e': last.lastFitnessError, ':arn': last.lastFitnessArn,
        ':u': last.lastFitnessAt,
      },
    }));
  } catch { /* recording is best-effort; still return the result */ }

  return json(200, result);
}

/**
 * P3 — recent per-agent usage metrics (Invocations / avg Latency / Tokens) for
 * one slot, read best-effort from CloudWatch. Owner-scoped; returns nulls (UI
 * shows "n/a") when the runtime has no ARN or no published metrics.
 */
async function handleAgentMetrics(
  ownerId: string, event: APIGatewayProxyEvent, prober: RuntimeProber,
): Promise<APIGatewayProxyResult> {
  const teamId = event.queryStringParameters?.teamId;
  const positionRaw = event.queryStringParameters?.position;
  const position = Number(positionRaw);
  if (!teamId) return json(400, { error: 'teamId query param required' });
  if (!Number.isInteger(position) || position < 0 || position > 4) {
    return json(400, { error: 'position must be an integer 0–4' });
  }
  const team = await getTeam(teamId);
  if (!team) return json(404, { error: 'team not found' });
  if (team.owner_id !== ownerId) return json(403, { error: 'forbidden' });

  const slot = await doc.send(new GetCommand({
    TableName: AGENTS_TABLE, Key: { team_id: teamId, position },
  }));
  const arn = (slot.Item?.agentArn as string) || '';
  const empty: RuntimeMetrics = { invocations: null, avgLatencyMs: null, tokens: null, windowHours: 24 };
  if (!arn || !prober.metrics) return json(200, empty);
  const metrics = await prober.metrics(arn);
  return json(200, metrics);
}

// ---- router ---------------------------------------------------------------

/**
 * Test seam for the AgentCore prober. The handler is invoked by Lambda as
 * `handler(event, context)`, so the prober override MUST NOT be a positional
 * handler parameter — otherwise Lambda's `context` object is bound to it and
 * `?? makeAwsProber()` keeps `context` (which has no `describe`), producing
 * `TypeError: t.describe is not a function` → FAIL — UNREACHABLE on every test.
 * Tests call `__setProberForTests(mock)` instead.
 */
let proberForTests: RuntimeProber | null = null;
export function __setProberForTests(p: RuntimeProber | null): void { proberForTests = p; }

export const handler = async (
  event: APIGatewayProxyEvent,
): Promise<APIGatewayProxyResult> => {
  const ownerId = getOwnerId(event);
  if (!ownerId) return json(401, { error: 'unauthorized' });

  const method = event.httpMethod;
  // Resource path as configured in API Gateway (e.g. /v1/teams/{teamId}).
  const resource = event.resource || event.path || '';
  const pathParams = event.pathParameters || {};

  try {
    if (method === 'GET' && resource.endsWith('/teams/mine')) {
      return await handleListMine(ownerId);
    }
    if (method === 'GET' && resource.endsWith('/me/team')) {
      // Team-code player session: return the player's own team (scope from the
      // authorizer context) + agents + readiness.
      const auth = event.requestContext?.authorizer as any;
      const myTeamId = auth?.team_id;
      if (!myTeamId) return json(400, { error: 'no team in session' });
      return await handleGetTeam(ownerId, myTeamId);
    }
    if (method === 'POST' && resource.endsWith('/teams')) {
      return await handleCreateTeam(ownerId, event);
    }
    if (method === 'GET' && resource.endsWith('/teams/{teamId}')) {
      return await handleGetTeam(ownerId, pathParams.teamId!);
    }
    if (method === 'PUT' && resource.endsWith('/teams/{teamId}')) {
      return await handleEditTeam(ownerId, pathParams.teamId!, event);
    }
    if (method === 'GET' && resource.endsWith('/agents')) {
      return await handleListAgents(ownerId, event);
    }
    if (method === 'POST' && resource.endsWith('/agents/{agentId}/test')) {
      // Statically-imported prober (tests still inject proberOverride). The
      // earlier `await import('./aws-prober')` form was mangled by esbuild's
      // minified lazy-ESM wrapper so the returned object lost its methods
      // (`t.describe is not a function` → every test reported UNREACHABLE). The
      // AgentCore SDK is bundled now (not external), so there's no reason to
      // defer the import — a normal top-level import is correct and robust.
      const prober = proberForTests ?? makeAwsProber();
      return await handleFitnessTest(ownerId, event, prober);
    }
    if (method === 'GET' && resource.endsWith('/agents/{agentId}/metrics')) {
      const prober = proberForTests ?? makeAwsProber();
      return await handleAgentMetrics(ownerId, event, prober);
    }
    if (method === 'PUT' && resource.endsWith('/agents/{agentId}')) {
      return await handleUpdateAgent(ownerId, pathParams.agentId!, event);
    }
    return json(404, { error: 'not found' });
  } catch (err) {
    return json(500, { error: 'internal error', detail: String(err).slice(0, 200) });
  }
};

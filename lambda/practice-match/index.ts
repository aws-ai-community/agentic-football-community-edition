/**
 * Task 7.1 — practice-match trigger + session polling.
 *
 *   POST /practice-matches   { team_id, away_bot_key }
 *       → validates the caller owns the team + the team is playable,
 *         creates a `starting` session, async-invokes the Match Runner
 *         (InvocationType=Event), returns { match_id, session_id, status }.
 *   GET  /sessions/{sessionId}
 *       → returns the session status for polling (starting/in_progress/
 *         completed/failed) without a blocking request (Req 6.2).
 */

import type { APIGatewayProxyEvent, APIGatewayProxyResult } from 'aws-lambda';
import { DynamoDBClient } from '@aws-sdk/client-dynamodb';
import { DynamoDBDocumentClient, GetCommand, PutCommand, QueryCommand, ScanCommand } from '@aws-sdk/lib-dynamodb';
import { S3Client, GetObjectCommand } from '@aws-sdk/client-s3';
import { ECSClient, RunTaskCommand, ListTasksCommand } from '@aws-sdk/client-ecs';
import { randomUUID } from 'crypto';

import { getPrincipal } from '../auth/principal';

const doc = DynamoDBDocumentClient.from(new DynamoDBClient({}));
const s3 = new S3Client({});
const ecs = new ECSClient({});

const SESSIONS_TABLE = process.env.SESSIONS_TABLE as string;
const AGENTS_TABLE = process.env.AGENTS_TABLE as string;
const TEAMS_TABLE = process.env.TEAMS_TABLE as string;
const MATCHES_TABLE = process.env.MATCHES_TABLE as string;
// GSI on af-sessions keyed by match_id → look up an in-progress match's session
// (used for ownership checks while a match is LIVE, before any af-matches record
// exists). Added by CDK; falls back to a scan if unset (dev).
const SESSIONS_MATCH_INDEX = process.env.SESSIONS_MATCH_INDEX || 'match_id-index';

// Game Hub on-demand launch (G2). Set by CDK when the hub stack is present.
// The hub task now runs the match SIMULATION co-located with the WebSocket
// server, so it is launched at MATCH START (startMatch) — not when the viewer
// opens — and streams the match live.
const HUB_ENDPOINTS_TABLE = process.env.HUB_ENDPOINTS_TABLE || '';
const HUB_CLUSTER_ARN = process.env.HUB_CLUSTER_ARN || '';
const HUB_TASK_DEF_ARN = process.env.HUB_TASK_DEF_ARN || '';
const HUB_SUBNETS = (process.env.HUB_SUBNETS || '').split(',').filter(Boolean);
const HUB_SECURITY_GROUP = process.env.HUB_SECURITY_GROUP || '';
const HUB_CONTAINER_NAME = process.env.HUB_CONTAINER_NAME || 'hub';
const HUB_URL_BASE = process.env.HUB_URL_BASE || '';   // wss://<dist>.cloudfront.net

const headers = {
  'Content-Type': 'application/json',
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Headers': 'Content-Type,Authorization',
};
const json = (statusCode: number, body: unknown): APIGatewayProxyResult => ({
  statusCode, headers, body: JSON.stringify(body),
});

const ARN_RE = /^arn:aws[a-z-]*:bedrock-agentcore:[a-z]{2}-[a-z]+-\d:\d{12}:runtime\/[A-Za-z0-9_.-]+$/;
const VALID_BOTS = new Set(['balanced', 'aggressive', 'defensive']);

/** Is the Game Hub configured (CDK wired the task def + cluster + URL base)? */
function hubConfigured(): boolean {
  return Boolean(HUB_TASK_DEF_ARN && HUB_CLUSTER_ARN && HUB_URL_BASE);
}

// The ONE shared hub registers under this fixed key (must match the hub task's
// ACTIVE_HUB_KEY + the edge resolver). We launch a hub only if none is active.
const ACTIVE_HUB_KEY = '__active_hub__';

/**
 * Ensure the SHARED Game Hub Fargate task is running (ecs RunTask). ONE task
 * serves ALL matches: the Unity client connects to a fixed URL and names the
 * match in its join message, so there's no per-match task or routing. If a hub
 * is already registered (fresh endpoint under the fixed key) OR a task is
 * already running, we reuse it; otherwise we launch one. The hub starts each
 * match's simulation lazily when the first viewer joins it.
 *
 * The viewer connects to `wss://<host>/ISoccerGameHub/Connect` (host only); the
 * returned `url` is just the host base (Unity appends the path + sends matchId
 * in the join).
 */
/**
 * Is the ONE shared hub actually REACHABLE right now? True only when its
 * endpoint row is present AND fresh (not within the grace margin of expiry).
 * This is the signal the viewer must wait on: a `pending`/`running` ECS task is
 * NOT enough — the Unity client's WebSocket upgrade 503s until the task has
 * discovered its public IP and written the endpoint row (~25-30s after
 * RunTask). Booting Unity before then starts its short (~15s) retry countdown
 * against a dead hub, so it gives up and hangs on "Waiting for server".
 */
async function hubEndpointReady(): Promise<boolean> {
  if (!HUB_ENDPOINTS_TABLE) return false;
  const existing = (await doc.send(new GetCommand({
    TableName: HUB_ENDPOINTS_TABLE, Key: { match_id: ACTIVE_HUB_KEY },
  }))).Item;
  const nowSec = Math.floor(Date.now() / 1000);
  return Boolean(existing?.ip && (existing.expires_at ?? 0) > nowSec + 60);
}

/** Task ARNs whose status row (`task:<arn>`, written by the hub heartbeat) says draining. */
async function drainingHubTasks(): Promise<Set<string>> {
  const out = new Set<string>();
  if (!HUB_ENDPOINTS_TABLE) return out;
  try {
    const res = await doc.send(new ScanCommand({
      TableName: HUB_ENDPOINTS_TABLE,
      FilterExpression: 'draining = :t',
      ExpressionAttributeValues: { ':t': true },
    }));
    for (const it of res.Items ?? []) if (it.task_id) out.add(String(it.task_id));
  } catch { /* unknown: treat as not draining */ }
  return out;
}

async function launchHubTask(matchId: string): Promise<{ url: string; launched: boolean; reused: boolean; ready: boolean }> {
  const url = HUB_URL_BASE;   // host only — Unity appends /ISoccerGameHub/Connect

  // Already registered + fresh? reuse — and it's READY to accept connections.
  if (await hubEndpointReady()) {
    return { url, launched: false, reused: true, ready: true };
  }

  // Not registered yet — but a task may be booting (not yet registered). Avoid a
  // duplicate launch by checking for any running/pending hub task first. NOTE:
  // a booting task is NOT ready — the endpoint row isn't written until it has a
  // public IP, so report ready:false so the viewer keeps polling.
  try {
    const running = await ecs.send(new ListTasksCommand({
      cluster: HUB_CLUSTER_ARN, desiredStatus: 'RUNNING',
    }));
    const pending = await ecs.send(new ListTasksCommand({
      cluster: HUB_CLUSTER_ARN, desiredStatus: 'PENDING',
    }));
    const live = [...(running.taskArns ?? []), ...(pending.taskArns ?? [])];
    // A hub past its max lifetime is DRAINING (finishing matches, refusing new
    // ones, route row removed): it does not count, so a fresh hub is launched.
    const draining = await drainingHubTasks();
    if (live.some((arn) => !draining.has(arn))) {
      return { url, launched: false, reused: true, ready: false };
    }
  } catch { /* fall through to launch */ }

  await ecs.send(new RunTaskCommand({
    cluster: HUB_CLUSTER_ARN,
    taskDefinition: HUB_TASK_DEF_ARN,
    launchType: 'FARGATE',
    count: 1,
    networkConfiguration: {
      awsvpcConfiguration: {
        subnets: HUB_SUBNETS,
        securityGroups: HUB_SECURITY_GROUP ? [HUB_SECURITY_GROUP] : undefined,
        assignPublicIp: 'ENABLED',   // public IP so the edge can reach it (no NAT)
      },
    },
    // No MATCH_ID override: the shared hub runs any match, started lazily from
    // the join message's match id.
  }));
  // Just launched — definitely not ready yet (cold start ~25-30s).
  return { url, launched: true, reused: false, ready: false };
}

/** Find the session row for a match_id (GSI, scan fallback) — the owner source
 * of truth while a match is LIVE (before any af-matches record exists). */
async function sessionForMatch(matchId: string): Promise<any | undefined> {
  try {
    const q = await doc.send(new QueryCommand({
      TableName: SESSIONS_TABLE,
      IndexName: SESSIONS_MATCH_INDEX,
      KeyConditionExpression: 'match_id = :m',
      ExpressionAttributeValues: { ':m': matchId },
      Limit: 1,
    }));
    if (q.Items && q.Items.length) return q.Items[0];
  } catch { /* no GSI (dev) → fall through to scan */ }
  const r = await doc.send(new ScanCommand({
    TableName: SESSIONS_TABLE,
    FilterExpression: 'match_id = :m',
    ExpressionAttributeValues: { ':m': matchId },
    Limit: 1,
  })).catch(() => undefined);
  return r?.Items?.[0];
}

async function startMatch(event: APIGatewayProxyEvent, ownerId: string) {
  let body: any;
  try { body = JSON.parse(event.body || '{}'); } catch { return json(400, { error: 'invalid JSON' }); }

  const teamId = body.team_id;
  const botKey = body.away_bot_key;
  if (!teamId) return json(400, { error: 'team_id is required' });
  if (!VALID_BOTS.has(botKey)) return json(400, { error: 'away_bot_key must be balanced|aggressive|defensive' });

  // ownership check (Req 1.6 / 2.5)
  const team = (await doc.send(new GetCommand({ TableName: TEAMS_TABLE, Key: { team_id: teamId } }))).Item;
  if (!team) return json(404, { error: 'team not found' });
  if (team.owner_id !== ownerId) return json(403, { error: 'forbidden' });

  // load the 5 agent slots; team must be playable (all valid ARNs) — Req 6.1 / 2.4
  const agentsRes = await doc.send(new QueryCommand({
    TableName: AGENTS_TABLE,
    KeyConditionExpression: 'team_id = :t',
    ExpressionAttributeValues: { ':t': teamId },
  }));
  const agents = (agentsRes.Items as any[]) ?? [];
  const missing: number[] = [];
  for (let pos = 0; pos < 5; pos++) {
    const a = agents.find((x) => x.position === pos);
    if (!a || !a.agentArn || !ARN_RE.test(a.agentArn)) missing.push(pos);
  }
  if (missing.length > 0) {
    return json(409, { error: 'team not playable', missing_slots: missing });
  }

  const matchId = randomUUID();
  const sessionId = randomUUID();
  const now = new Date().toISOString();

  // The session row is the live match's spec source: the hub task reads it (by
  // match_id) to resolve team_id/away_bot_key, then loads the full roster from
  // af-teams/af-agents/af-bot-teams. No payload is passed through RunTask.
  await doc.send(new PutCommand({
    TableName: SESSIONS_TABLE,
    Item: {
      session_id: sessionId, match_id: matchId, owner_id: ownerId,
      status: 'starting', team_id: teamId, away_bot_key: botKey,
      created_at: now, updated_at: now,
    },
  }));

  // Launch the co-located Game Hub task NOW (match start). It runs the
  // simulation and streams it live; the browser opens the viewer and connects
  // to the returned wss:// URL. If the hub isn't configured (e.g. a stripped
  // dev stack) the session still exists; the viewer's startHub will report it.
  let hubUrl: string | undefined;
  if (hubConfigured()) {
    try {
      const launched = await launchHubTask(matchId);
      hubUrl = launched.url;
    } catch (e) {
      // Don't fail match creation if the launch hiccups — the viewer's startHub
      // call will retry the launch. Log for diagnosis.
      console.error('[practice-match] hub launch failed:', String(e).slice(0, 300));
    }
  }

  return json(201, {
    match_id: matchId, session_id: sessionId, status: 'starting',
    ...(hubUrl ? { hub_url: hubUrl } : {}),
  });
}

/** Task 10A.3 — the caller's match history (newest first), owner-scoped. */
async function listMatches(ownerId: string) {
  const r = await doc.send(new QueryCommand({
    TableName: MATCHES_TABLE,
    IndexName: 'owner_id-index',
    KeyConditionExpression: 'owner_id = :o',
    ExpressionAttributeValues: { ':o': ownerId },
    ScanIndexForward: false,     // newest first (created_at SK)
    Limit: 50,
  }));
  const items = ((r.Items as any[]) ?? []).map((m) => ({
    match_id: m.match_id, status: m.status,
    home_team_name: m.home_team_name, away_team_name: m.away_team_name,
    result: m.result, winner: m.winner, is_practice: m.is_practice,
    tournament_id: m.tournament_id, created_at: m.created_at,
  }));
  return json(200, { items });
}

/**
 * Req 10.1 — the raw per-tick agent replies for a match (ground truth), so the
 * owner can inspect exactly what each agent decided. Owner-scoped; the replies
 * are stored in S3 (matches/{id}/raw-replies.json) with a pointer on the record.
 */
async function getRawReplies(matchId: string, ownerId: string) {
  const m = (await doc.send(new GetCommand({ TableName: MATCHES_TABLE, Key: { match_id: matchId } }))).Item;
  if (!m) return json(404, { error: 'match not found' });
  if (m.owner_id && m.owner_id !== ownerId) return json(403, { error: 'forbidden' });
  const ref: string | undefined = m.raw_replies_ref;
  if (!ref) return json(200, { match_id: matchId, ticks: [] });

  // ref is s3://<bucket>/<key>
  const without = ref.replace(/^s3:\/\//, '');
  const slash = without.indexOf('/');
  const bucket = without.slice(0, slash);
  const key = without.slice(slash + 1);
  const obj = await s3.send(new GetObjectCommand({ Bucket: bucket, Key: key }));
  const text = await obj.Body!.transformToString();
  return json(200, { match_id: matchId, ticks: JSON.parse(text) });
}

/**
 * G2 — on-demand Game Hub launch. When the owner opens the match viewer, launch
 * a Fargate hub task for this match (ecs RunTask) if one isn't already live, and
 * return the trust-free `wss://<dist>.cloudfront.net/<matchId>` URL. The task
 * registers its public IP in af-hub-endpoints and self-terminates when idle, so
 * there's no standing cost. Idempotent: a fresh endpoint row skips relaunch.
 */
async function startHub(matchId: string, ownerId: string): Promise<APIGatewayProxyResult> {
  if (!hubConfigured()) {
    return json(503, { error: 'game hub not configured' });
  }

  // Ownership: while a match is LIVE there is no af-matches record yet (it's
  // written only at the whistle), so the SESSION is the source of truth. Fall
  // back to the match record for already-completed matches (replay viewing).
  const session = await sessionForMatch(matchId);
  if (session) {
    if (session.owner_id && session.owner_id !== ownerId) return json(403, { error: 'forbidden' });
  } else {
    const m = (await doc.send(new GetCommand({ TableName: MATCHES_TABLE, Key: { match_id: matchId } }))).Item;
    if (!m) return json(404, { error: 'match not found' });
    if (m.owner_id && m.owner_id !== ownerId) return json(403, { error: 'forbidden' });
  }

  // Idempotent: reuses an already-registered task; else launches one. (For a
  // live match the task was already launched at startMatch — this typically
  // returns `reused` once the task has registered its endpoint.)
  //
  // `ready` tells the viewer whether the hub can actually accept a WebSocket NOW
  // (endpoint registered + fresh). The Fargate hub cold-starts in ~25-30s, which
  // is longer than the Unity client's internal retry window (~15s), so the SPA
  // MUST poll this and only boot the Unity viewer once ready — otherwise Unity
  // 503s a few times and gives up on "Waiting for server". A 202 (not ready yet)
  // vs 200 (ready) lets the client distinguish without parsing the body, but the
  // body carries `ready` explicitly too.
  const { url, launched, reused, ready } = await launchHubTask(matchId);
  return json(ready ? 200 : 202, { url, launched, reused, ready });
}

async function getSession(sessionId: string, ownerId: string) {
  const s = (await doc.send(new GetCommand({ TableName: SESSIONS_TABLE, Key: { session_id: sessionId } }))).Item;
  if (!s) return json(404, { error: 'session not found' });
  if (s.owner_id && s.owner_id !== ownerId) return json(403, { error: 'forbidden' });
  return json(200, s);
}

export const handler = async (event: APIGatewayProxyEvent): Promise<APIGatewayProxyResult> => {
  const principal = getPrincipal(event as any);
  if (!principal || !principal.ownerId) return json(401, { error: 'unauthorized' });

  const method = event.httpMethod;
  const resource = event.resource || event.path || '';

  try {
    if (method === 'POST' && resource.endsWith('/practice-matches')) {
      return await startMatch(event, principal.ownerId);
    }
    if (method === 'GET' && resource.endsWith('/sessions/{sessionId}')) {
      return await getSession(event.pathParameters?.sessionId as string, principal.ownerId);
    }
    if (method === 'GET' && resource.endsWith('/matches/{matchId}/raw-replies')) {
      return await getRawReplies(event.pathParameters?.matchId as string, principal.ownerId);
    }
    if (method === 'POST' && resource.endsWith('/matches/{matchId}/hub')) {
      return await startHub(event.pathParameters?.matchId as string, principal.ownerId);
    }
    if (method === 'GET' && resource.endsWith('/matches')) {
      return await listMatches(principal.ownerId);
    }
    return json(404, { error: 'not found' });
  } catch (err) {
    return json(500, { error: 'internal error', detail: String(err).slice(0, 200) });
  }
};

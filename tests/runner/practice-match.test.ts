/**
 * Task 7.1 tests — practice-match trigger: ownership + playability checks,
 * session creation, async runner invoke, session polling.
 * Run: npx vitest run tests/runner
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';

const store = {
  teams: new Map<string, any>(), agents: [] as any[], sessions: new Map<string, any>(),
  endpoints: new Map<string, any>(),
};
// ECS RunTask launches of the co-located Game Hub task (replaces the old async
// Match Runner Lambda invoke — the hub now runs the simulation itself).
const runTasks: any[] = [];

const ddbSend = vi.fn(async (cmd: any) => {
  const n = cmd.__name;
  if (n === 'GetCommand') {
    if (cmd.input.Key.team_id) return { Item: store.teams.get(cmd.input.Key.team_id) };
    if (cmd.input.Key.session_id) return { Item: store.sessions.get(cmd.input.Key.session_id) };
    if (cmd.input.Key.match_id) return { Item: store.endpoints.get(cmd.input.Key.match_id) };
  }
  if (n === 'QueryCommand') {
    // agents query (team_id) OR the sessions-by-match GSI lookup (match_id)
    const v = cmd.input.ExpressionAttributeValues || {};
    if (v[':t']) return { Items: store.agents.filter((a) => a.team_id === v[':t']) };
    if (v[':m']) return { Items: [...store.sessions.values()].filter((s) => s.match_id === v[':m']) };
    return { Items: [] };
  }
  if (n === 'ScanCommand') {
    const v = cmd.input.ExpressionAttributeValues || {};
    if (v[':m']) return { Items: [...store.sessions.values()].filter((s) => s.match_id === v[':m']) };
    return { Items: [] };
  }
  if (n === 'PutCommand') {
    store.sessions.set(cmd.input.Item.session_id, cmd.input.Item);
    return {};
  }
  return {};
});

vi.mock('@aws-sdk/lib-dynamodb', () => {
  const tag = (n: string) => class { input: any; __name = n; constructor(i: any) { this.input = i; } };
  return {
    DynamoDBDocumentClient: { from: () => ({ send: ddbSend }) },
    GetCommand: tag('GetCommand'), PutCommand: tag('PutCommand'),
    QueryCommand: tag('QueryCommand'), ScanCommand: tag('ScanCommand'),
  };
});
vi.mock('@aws-sdk/client-dynamodb', () => ({ DynamoDBClient: class {} }));
vi.mock('@aws-sdk/client-s3', () => ({
  S3Client: class {}, GetObjectCommand: class { input: any; constructor(i: any) { this.input = i; } },
}));
vi.mock('@aws-sdk/client-ecs', () => ({
  ECSClient: class {
    async send(cmd: any) {
      if (cmd.__name === 'ListTasksCommand') return { taskArns: [] };   // no hub running yet
      runTasks.push(cmd.input);
      return { tasks: [{}] };
    }
  },
  RunTaskCommand: class { input: any; __name = 'RunTaskCommand'; constructor(i: any) { this.input = i; } },
  ListTasksCommand: class { input: any; __name = 'ListTasksCommand'; constructor(i: any) { this.input = i; } },
}));

process.env.SESSIONS_TABLE = 'af-sessions';
process.env.AGENTS_TABLE = 'af-agents';
process.env.TEAMS_TABLE = 'af-teams';
process.env.MATCHES_TABLE = 'af-matches';
// Hub config so the launch path is exercised (CDK sets these in prod).
process.env.HUB_ENDPOINTS_TABLE = 'af-hub-endpoints';
process.env.HUB_CLUSTER_ARN = 'arn:aws:ecs:us-east-1:123456789012:cluster/af-game-hub';
process.env.HUB_TASK_DEF_ARN = 'arn:aws:ecs:us-east-1:123456789012:task-definition/af-game-hub:1';
process.env.HUB_SUBNETS = 'subnet-a,subnet-b';
process.env.HUB_SECURITY_GROUP = 'sg-1';
process.env.HUB_CONTAINER_NAME = 'hub';
process.env.HUB_URL_BASE = 'wss://d1.cloudfront.net';

const { handler } = await import('../../lambda/practice-match/index');

const ARN = (p: number) => `arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/a-${p}`;

function evt(method: string, resource: string, opts: any = {}): any {
  return {
    httpMethod: method, resource, path: resource,
    pathParameters: opts.pathParameters || null,
    body: opts.body ? JSON.stringify(opts.body) : null,
    requestContext: { authorizer: { owner_id: opts.owner ?? 'owner-A', team_id: opts.teamCtx } },
  };
}

function seedTeam(teamId: string, owner: string, playable = true) {
  store.teams.set(teamId, { team_id: teamId, owner_id: owner, name: 'My FC', formation: '1-2-1', tournament_id: '' });
  store.agents = [0, 1, 2, 3, 4].map((position) => ({
    team_id: teamId, position, agentArn: playable ? ARN(position) : null,
  }));
}

beforeEach(() => {
  store.teams.clear(); store.agents = []; store.sessions.clear(); store.endpoints.clear();
  runTasks.length = 0; ddbSend.mockClear();
});

describe('start practice match', () => {
  it('creates a starting session + launches the co-located hub task at match start', async () => {
    seedTeam('team-1', 'owner-A');
    const r = await handler(evt('POST', '/v1/practice-matches', {
      owner: 'owner-A', body: { team_id: 'team-1', away_bot_key: 'aggressive' },
    }));
    expect(r.statusCode).toBe(201);
    const b = JSON.parse(r.body);
    expect(b.status).toBe('starting');
    expect(b.match_id).toBeTruthy();
    // host-only hub URL (shared hub; Unity appends /ISoccerGameHub/Connect and
    // names the match in its join — no match id in the URL).
    expect(b.hub_url).toBe('wss://d1.cloudfront.net');
    // session persisted with the spec source (team_id + away_bot_key for the hub)
    const sess = store.sessions.get(b.session_id);
    expect(sess.status).toBe('starting');
    expect(sess.team_id).toBe('team-1');
    expect(sess.away_bot_key).toBe('aggressive');
    // the shared hub task is launched at match start WITHOUT a MATCH_ID override
    // (it serves any match, started lazily from the join message).
    expect(runTasks).toHaveLength(1);
    expect(runTasks[0].launchType).toBe('FARGATE');
    expect(runTasks[0].overrides).toBeUndefined();
  });

  it('rejects an unknown bot key', async () => {
    seedTeam('team-1', 'owner-A');
    const r = await handler(evt('POST', '/v1/practice-matches', {
      owner: 'owner-A', body: { team_id: 'team-1', away_bot_key: 'chaotic' },
    }));
    expect(r.statusCode).toBe(400);
  });

  it('403 when starting a match for another owner’s team', async () => {
    seedTeam('team-1', 'owner-A');
    const r = await handler(evt('POST', '/v1/practice-matches', {
      owner: 'owner-B', body: { team_id: 'team-1', away_bot_key: 'balanced' },
    }));
    expect(r.statusCode).toBe(403);
    expect(runTasks).toHaveLength(0);   // no hub launched for a rejected match
  });

  it('409 when the team is not playable (missing slots)', async () => {
    seedTeam('team-1', 'owner-A', false);
    const r = await handler(evt('POST', '/v1/practice-matches', {
      owner: 'owner-A', body: { team_id: 'team-1', away_bot_key: 'balanced' },
    }));
    expect(r.statusCode).toBe(409);
    expect(JSON.parse(r.body).missing_slots.length).toBe(5);
    expect(runTasks).toHaveLength(0);
  });

  it('401 without a principal', async () => {
    const r = await handler({ httpMethod: 'POST', resource: '/v1/practice-matches', requestContext: {} } as any);
    expect(r.statusCode).toBe(401);
  });
});

describe('start hub (viewer) — ownership via the live session', () => {
  it('launches/reuses the hub for the match owner (no af-matches record needed while live)', async () => {
    // A live match: only the session exists (match record is written at the whistle).
    store.sessions.set('sess-live', {
      session_id: 'sess-live', match_id: 'match-live', owner_id: 'owner-A',
      status: 'in_progress', team_id: 'team-1', away_bot_key: 'balanced',
    });
    const r = await handler(evt('POST', '/v1/matches/{matchId}/hub', {
      owner: 'owner-A', pathParameters: { matchId: 'match-live' },
    }));
    expect([200, 202]).toContain(r.statusCode);
    expect(JSON.parse(r.body).url).toBe('wss://d1.cloudfront.net');   // host only
  });

  it('403 for a non-owner viewing a live match', async () => {
    store.sessions.set('sess-live', {
      session_id: 'sess-live', match_id: 'match-live', owner_id: 'owner-A',
      status: 'in_progress', team_id: 'team-1', away_bot_key: 'balanced',
    });
    const r = await handler(evt('POST', '/v1/matches/{matchId}/hub', {
      owner: 'owner-B', pathParameters: { matchId: 'match-live' },
    }));
    expect(r.statusCode).toBe(403);
    expect(runTasks).toHaveLength(0);
  });

  it('404 when neither a session nor a match record exists', async () => {
    const r = await handler(evt('POST', '/v1/matches/{matchId}/hub', {
      owner: 'owner-A', pathParameters: { matchId: 'ghost' },
    }));
    expect(r.statusCode).toBe(404);
  });

  it('reports ready:false + 202 while the hub is still cold-starting (no fresh endpoint)', async () => {
    // No endpoint row registered yet (store.endpoints empty) → the hub cannot
    // accept a WebSocket, so the viewer must keep polling, not boot Unity.
    store.sessions.set('sess-live', {
      session_id: 'sess-live', match_id: 'match-live', owner_id: 'owner-A',
      status: 'in_progress', team_id: 'team-1', away_bot_key: 'balanced',
    });
    const r = await handler(evt('POST', '/v1/matches/{matchId}/hub', {
      owner: 'owner-A', pathParameters: { matchId: 'match-live' },
    }));
    expect(r.statusCode).toBe(202);
    expect(JSON.parse(r.body).ready).toBe(false);
  });

  it('reports ready:true + 200 once the hub endpoint is registered and fresh', async () => {
    store.sessions.set('sess-live', {
      session_id: 'sess-live', match_id: 'match-live', owner_id: 'owner-A',
      status: 'in_progress', team_id: 'team-1', away_bot_key: 'balanced',
    });
    // A fresh endpoint row under the fixed active-hub key → the hub is reachable.
    const nowSec = Math.floor(Date.now() / 1000);
    store.endpoints.set('__active_hub__', {
      match_id: '__active_hub__', ip: '203.0.113.10', port: 8765,
      expires_at: nowSec + 600,
    });
    const r = await handler(evt('POST', '/v1/matches/{matchId}/hub', {
      owner: 'owner-A', pathParameters: { matchId: 'match-live' },
    }));
    expect(r.statusCode).toBe(200);
    const body = JSON.parse(r.body);
    expect(body.ready).toBe(true);
    expect(body.reused).toBe(true);
    expect(body.url).toBe('wss://d1.cloudfront.net');
    expect(runTasks).toHaveLength(0);   // reused — no new task launched
  });
});

describe('poll session', () => {
  it('returns the session status for the owner', async () => {
    store.sessions.set('sess-1', { session_id: 'sess-1', owner_id: 'owner-A', status: 'in_progress' });
    const r = await handler(evt('GET', '/v1/sessions/{sessionId}', {
      owner: 'owner-A', pathParameters: { sessionId: 'sess-1' },
    }));
    expect(r.statusCode).toBe(200);
    expect(JSON.parse(r.body).status).toBe('in_progress');
  });

  it('403 polling another owner’s session', async () => {
    store.sessions.set('sess-1', { session_id: 'sess-1', owner_id: 'owner-A', status: 'completed' });
    const r = await handler(evt('GET', '/v1/sessions/{sessionId}', {
      owner: 'owner-B', pathParameters: { sessionId: 'sess-1' },
    }));
    expect(r.statusCode).toBe(403);
  });
});

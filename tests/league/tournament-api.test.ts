/**
 * Task 10.1 tests — admin tournament lifecycle/public-link (admin-api) +
 * player registration via event_code (team-login). DynamoDB mocked.
 * Run: npx vitest run tests/league
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';

const store = {
  tournaments: new Map<string, any>(), teams: new Map<string, any>(),
  agents: [] as any[], standings: new Map<string, any[]>(),
};

const send = vi.fn(async (cmd: any) => {
  const n = cmd.__name;
  if (n === 'PutCommand') {
    const it = cmd.input.Item;
    if (it.tournament_id && it.event_code !== undefined) store.tournaments.set(it.tournament_id, it);
    else if (it.team_id && it.team_code) store.teams.set(it.team_id, it);
    else store.agents.push(it);
    return {};
  }
  if (n === 'GetCommand') {
    return { Item: store.tournaments.get(cmd.input.Key.tournament_id) };
  }
  if (n === 'QueryCommand') {
    const idx = cmd.input.IndexName;
    if (idx === 'event_code-index') {
      const c = cmd.input.ExpressionAttributeValues[':c'];
      return { Items: [...store.tournaments.values()].filter((t) => t.event_code === c) };
    }
    // standings read: KeyConditionExpression 'tournament_id = :t'
    if (cmd.input.ExpressionAttributeValues && ':t' in cmd.input.ExpressionAttributeValues) {
      const tid = cmd.input.ExpressionAttributeValues[':t'];
      return { Items: store.standings.get(tid) ?? [] };
    }
    return { Items: [] };
  }
  if (n === 'UpdateCommand') {
    const t = { ...store.tournaments.get(cmd.input.Key.tournament_id) };
    const v = cmd.input.ExpressionAttributeValues;
    if (':s' in v) t.status = v[':s'];
    if (':p' in v) t.public_slug = v[':p'];
    t.updated_at = 'now';
    store.tournaments.set(t.tournament_id, t);
    return { Attributes: t };
  }
  return {};
});

vi.mock('@aws-sdk/lib-dynamodb', () => {
  const tag = (n: string) => class { input: any; __name = n; constructor(i: any) { this.input = i; } };
  return {
    DynamoDBDocumentClient: { from: () => ({ send }) },
    GetCommand: tag('GetCommand'), PutCommand: tag('PutCommand'),
    UpdateCommand: tag('UpdateCommand'), QueryCommand: tag('QueryCommand'),
  };
});
vi.mock('@aws-sdk/client-dynamodb', () => ({ DynamoDBClient: class {} }));

process.env.TOURNAMENTS_TABLE = 'af-tournaments';
process.env.TEAMS_TABLE = 'af-teams';
process.env.AGENTS_TABLE = 'af-agents';
process.env.STANDINGS_TABLE = 'af-standings';
process.env.SESSION_SECRET = 'unit-secret';

const admin = await import('../../lambda/admin-api/index');
const login = await import('../../lambda/team-login/index');

const ADMIN = { claims: { sub: 'admin-1', 'cognito:groups': ['admin'] } };
function aEvt(method: string, resource: string, opts: any = {}): any {
  return {
    httpMethod: method, resource,
    pathParameters: opts.pathParameters || null,
    body: opts.body ? JSON.stringify(opts.body) : null,
    requestContext: { authorizer: opts.auth ?? ADMIN },
  };
}

beforeEach(() => {
  store.tournaments.clear(); store.teams.clear(); store.agents = [];
  store.standings.clear(); send.mockClear();
});

async function createTournament() {
  const r = await admin.handler(aEvt('POST', '/v1/admin/tournaments', { body: { name: 'AFC August' } }));
  return JSON.parse(r.body);
}

describe('admin tournament lifecycle (Req 9.1.1/9.1.4)', () => {
  it('creates in registration with an event_code', async () => {
    const t = await createTournament();
    expect(t.status).toBe('registration');
    expect(t.event_code).toMatch(/^[A-Z0-9]{8}$/);
  });

  it('advances registration -> in_progress -> completed -> archived', async () => {
    const t = await createTournament();
    const step = async (to: string) => JSON.parse((await admin.handler(
      aEvt('PUT', '/v1/admin/tournaments/{tournamentId}/status', {
        pathParameters: { tournamentId: t.tournament_id }, body: { status: to },
      }))).body);
    expect((await step('in_progress')).status).toBe('in_progress');
    expect((await step('completed')).status).toBe('completed');
    expect((await step('archived')).status).toBe('archived');
  });

  it('rejects an invalid transition (409)', async () => {
    const t = await createTournament();
    const r = await admin.handler(aEvt('PUT', '/v1/admin/tournaments/{tournamentId}/status', {
      pathParameters: { tournamentId: t.tournament_id }, body: { status: 'completed' },  // skip
    }));
    expect(r.statusCode).toBe(409);
  });

  it('mints a public link slug', async () => {
    const t = await createTournament();
    const r = await admin.handler(aEvt('POST', '/v1/admin/tournaments/{tournamentId}/public-link', {
      pathParameters: { tournamentId: t.tournament_id },
    }));
    expect(r.statusCode).toBe(200);
    const link = JSON.parse(r.body);
    expect(link.slug).toBeTruthy();
    expect(link.url).toBe(`/e/${link.slug}/`);
  });

  it('non-admin cannot manage tournaments (403)', async () => {
    const t = await createTournament();
    const r = await admin.handler(aEvt('PUT', '/v1/admin/tournaments/{tournamentId}/status', {
      auth: { claims: { sub: 'u', 'cognito:groups': ['players'] } },
      pathParameters: { tournamentId: t.tournament_id }, body: { status: 'in_progress' },
    }));
    expect(r.statusCode).toBe(403);
  });
});

describe('player registration via event_code (Req 9.1.2)', () => {
  function rEvt(body: any): any {
    return { httpMethod: 'POST', resource: '/v1/tournaments/register', body: JSON.stringify(body) };
  }

  it('registers a team + issues a team_code + 5 slots', async () => {
    const t = await createTournament();
    const r = await login.handler(rEvt({ event_code: t.event_code, team_name: 'My FC' }));
    expect(r.statusCode).toBe(201);
    const reg = JSON.parse(r.body);
    expect(reg.team_code).toMatch(/^[0-9A-F]{32}$/);
    expect(reg.tournament_id).toBe(t.tournament_id);
    expect(store.agents.filter((a) => a.team_id === reg.team_id)).toHaveLength(5);
  });

  it('rejects an unknown event_code (404)', async () => {
    const r = await login.handler(rEvt({ event_code: 'NOPE1234', team_name: 'X' }));
    expect(r.statusCode).toBe(404);
  });

  it('refuses registration when not open (409)', async () => {
    const t = await createTournament();
    // advance out of registration
    await admin.handler(aEvt('PUT', '/v1/admin/tournaments/{tournamentId}/status', {
      pathParameters: { tournamentId: t.tournament_id }, body: { status: 'in_progress' },
    }));
    const r = await login.handler(rEvt({ event_code: t.event_code, team_name: 'Late FC' }));
    expect(r.statusCode).toBe(403);
  });

  it('requires a team_name', async () => {
    const t = await createTournament();
    const r = await login.handler(rEvt({ event_code: t.event_code }));
    expect(r.statusCode).toBe(400);
  });
});

describe('public standings read (Req 9.3)', () => {
  it('returns ranked standings for a tournament', async () => {
    store.standings.set('tour-1', [
      { rank: 1, team_id: 'a', points: 6 },
      { rank: 2, team_id: 'b', points: 3 },
    ]);
    const r = await login.handler({
      httpMethod: 'GET', resource: '/v1/tournaments/{tournamentId}/standings',
      pathParameters: { tournamentId: 'tour-1' },
    } as any);
    expect(r.statusCode).toBe(200);
    const body = JSON.parse(r.body);
    expect(body.tournament_id).toBe('tour-1');
    expect(body.items[0].rank).toBe(1);
    expect(body.items.map((x: any) => x.team_id)).toEqual(['a', 'b']);
  });
});

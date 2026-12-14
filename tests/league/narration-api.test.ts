/**
 * Task 10.3 handler tests — summary caching, narration read, coach-chat post/get.
 * DynamoDB mocked; Bedrock invoke injected. Run: npx vitest run tests/league
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';

const store = { matches: new Map<string, any>() };
const send = vi.fn(async (cmd: any) => {
  const n = cmd.__name;
  if (n === 'GetCommand') return { Item: store.matches.get(cmd.input.Key.match_id) };
  if (n === 'UpdateCommand') {
    const m = { ...store.matches.get(cmd.input.Key.match_id) };
    const v = cmd.input.ExpressionAttributeValues;
    if (':s' in v) m.summary = v[':s'];
    if (':c' in v) m.coach_chat = v[':c'];
    store.matches.set(m.match_id, m);
    return {};
  }
  return {};
});

vi.mock('@aws-sdk/lib-dynamodb', () => {
  const tag = (n: string) => class { input: any; __name = n; constructor(i: any) { this.input = i; } };
  return {
    DynamoDBDocumentClient: { from: () => ({ send }) },
    GetCommand: tag('GetCommand'), UpdateCommand: tag('UpdateCommand'),
  };
});
vi.mock('@aws-sdk/client-dynamodb', () => ({ DynamoDBClient: class {} }));

process.env.MATCHES_TABLE = 'af-matches';
const { handler } = await import('../../lambda/narration/index');

const invoke = async () => 'My FC won 2-1. Tip: press higher.';

function evt(method: string, resource: string, opts: any = {}): any {
  return {
    httpMethod: method, resource,
    pathParameters: opts.pathParameters || null,
    queryStringParameters: opts.query || null,
    body: opts.body ? JSON.stringify(opts.body) : null,
    requestContext: { authorizer: opts.auth },
  };
}

function seedMatch(id: string) {
  store.matches.set(id, {
    match_id: id, home_team_name: 'My FC', away_team_name: 'Bots',
    result: { home_score: 2, away_score: 1 },
    command_tallies: { home: { SHOOT: 5 }, away: { PRESS_BALL: 20 } },
    goals: [{ team_code: 'home', game_time: 40 }],
  });
}

beforeEach(() => { store.matches.clear(); send.mockClear(); });

describe('summary route', () => {
  it('generates + caches, then serves cached on the next call', async () => {
    seedMatch('m-1');
    const r1 = await handler(evt('GET', '/v1/matches/{matchId}/summary', { pathParameters: { matchId: 'm-1' } }), invoke);
    expect(r1.statusCode).toBe(200);
    const s1 = JSON.parse(r1.body);
    expect(s1.cached).toBe(false);
    expect(s1.overview).toBeTruthy();
    // second call returns cached
    const r2 = await handler(evt('GET', '/v1/matches/{matchId}/summary', { pathParameters: { matchId: 'm-1' } }), invoke);
    expect(JSON.parse(r2.body).cached).toBe(true);
  });

  it('404 for an unknown match', async () => {
    const r = await handler(evt('GET', '/v1/matches/{matchId}/summary', { pathParameters: { matchId: 'nope' } }), invoke);
    expect(r.statusCode).toBe(404);
  });
});

describe('narration route', () => {
  it('returns empty narration by default', async () => {
    seedMatch('m-1');
    const r = await handler(evt('GET', '/v1/matches/{matchId}/narration', { pathParameters: { matchId: 'm-1' } }), invoke);
    expect(JSON.parse(r.body)).toEqual({ lines: [], latestSeq: 0 });
  });
});

describe('coach-chat routes', () => {
  it('posts a coach line (authed) then reads it back', async () => {
    seedMatch('m-1');
    const post = await handler(evt('POST', '/v1/matches/{matchId}/coach-chat', {
      pathParameters: { matchId: 'm-1' }, auth: { owner_id: 'owner-A', team_id: 't1' },
      body: { text: 'press higher' },
    }), invoke);
    expect(post.statusCode).toBe(201);
    expect(JSON.parse(post.body).chat[0].text).toBe('press higher');

    const get = await handler(evt('GET', '/v1/matches/{matchId}/coach-chat', { pathParameters: { matchId: 'm-1' } }), invoke);
    expect(JSON.parse(get.body).chat).toHaveLength(1);
  });

  it('401 posting without a principal', async () => {
    seedMatch('m-1');
    const r = await handler(evt('POST', '/v1/matches/{matchId}/coach-chat', {
      pathParameters: { matchId: 'm-1' }, body: { text: 'hi' },
    }), invoke);
    expect(r.statusCode).toBe(401);
  });

  it('400 on empty message', async () => {
    seedMatch('m-1');
    const r = await handler(evt('POST', '/v1/matches/{matchId}/coach-chat', {
      pathParameters: { matchId: 'm-1' }, auth: { owner_id: 'owner-A' }, body: { text: '' },
    }), invoke);
    expect(r.statusCode).toBe(400);
  });
});

describe('models route', () => {
  it('lists the default + premium models', async () => {
    const r = await handler(evt('GET', '/v1/narration/models'), invoke);
    const body = JSON.parse(r.body);
    expect(body.default).toMatch(/micro/);
    expect(Array.isArray(body.premium)).toBe(true);
  });
});

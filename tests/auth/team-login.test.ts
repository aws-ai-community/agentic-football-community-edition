/**
 * Task 6.2 tests — team-code login + Lambda authorizer.
 * Run: npx vitest run tests/auth
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';

const store = {
  teams: [] as any[],
  tournaments: new Map<string, any>(),
  // For the by-slug scan: full table contents + rows keyed by tournament_id.
  tournamentRows: [] as any[],
  standings: new Map<string, any[]>(),
};

const send = vi.fn(async (cmd: any) => {
  const name = (cmd as any).__name;
  if (name === 'QueryCommand') {
    // Standings read (keyed by tournament_id) vs team lookup (team_code GSI).
    const vals = cmd.input.ExpressionAttributeValues || {};
    if (vals[':t'] !== undefined) {
      return { Items: store.standings.get(vals[':t']) ?? [] };
    }
    return { Items: store.teams.filter((t) => t.team_code === vals[':c']) };
  }
  if (name === 'GetCommand') {
    return { Item: store.tournaments.get(cmd.input.Key.tournament_id) };
  }
  if (name === 'ScanCommand') {
    // Emulate DynamoDB paging: return ONE row per page (the handler must
    // paginate past a non-matching first page instead of 404-ing).
    const slug = cmd.input.ExpressionAttributeValues[':s'];
    const start = cmd.input.ExclusiveStartKey ? cmd.input.ExclusiveStartKey.i : 0;
    const row = store.tournamentRows[start];
    const nextIdx = start + 1;
    const match = row && row.public_slug === slug ? [row] : [];
    const more = nextIdx < store.tournamentRows.length;
    return {
      Items: match,
      LastEvaluatedKey: more ? { i: nextIdx } : undefined,
    };
  }
  return {};
});

vi.mock('@aws-sdk/lib-dynamodb', () => {
  const tag = (n: string) => class { input: any; __name = n; constructor(i: any) { this.input = i; } };
  return {
    DynamoDBDocumentClient: { from: () => ({ send }) },
    QueryCommand: tag('QueryCommand'),
    GetCommand: tag('GetCommand'),
    PutCommand: tag('PutCommand'),
    ScanCommand: tag('ScanCommand'),
  };
});
vi.mock('@aws-sdk/client-dynamodb', () => ({ DynamoDBClient: class {} }));

process.env.TEAMS_TABLE = 'af-teams';
process.env.TOURNAMENTS_TABLE = 'af-tournaments';
process.env.STANDINGS_TABLE = 'af-standings';
process.env.SESSION_SECRET = 'unit-secret';

const { handler: loginHandler } = await import('../../lambda/team-login/index');
const { handler: authorizerHandler } = await import('../../lambda/authorizer/index');
const { verifySessionToken } = await import('../../lambda/auth/session-token');

function loginEvt(code: any): any {
  return { body: JSON.stringify({ team_code: code }) };
}

beforeEach(() => {
  store.teams = [
    { team_id: 't1', team_code: 'CODE-ACTIVE', owner_id: 'o1', name: 'Active FC', formation: '1-2-1', tournament_id: 'tourA' },
    { team_id: 't2', team_code: 'CODE-ARCHIVED', owner_id: 'o2', name: 'Old FC', formation: '2-1-1', tournament_id: 'tourZ' },
    { team_id: 't3', team_code: 'CODE-NOTOUR', owner_id: 'o3', name: 'Free FC', formation: '1-2-1', tournament_id: null },
  ];
  store.tournaments = new Map([
    ['tourA', { tournament_id: 'tourA', status: 'in_progress' }],
    ['tourZ', { tournament_id: 'tourZ', status: 'archived' }],
  ]);
  // Full table for the by-slug scan: the matching row is NOT first, so a
  // single-page (Limit:1) scan would miss it — this reproduces the live 404.
  store.tournamentRows = [
    { tournament_id: 'tourA', name: 'Alpha', status: 'registration', public_slug: 'SLUG-A' },
    { tournament_id: 'tourB', name: 'Bravo', status: 'in_progress', public_slug: 'SLUG-B' },
  ];
  store.standings = new Map([
    ['tourB', [{ rank: 1, team_id: 'x', team_name: 'X', points: 3 }]],
  ]);
  send.mockClear();
});

describe('public leaderboard by slug (Req 9.1.3)', () => {
  const slugEvt = (slug: string): any => ({
    httpMethod: 'GET',
    resource: '/v1/tournaments/by-slug/{slug}/standings',
    pathParameters: { slug },
  });

  it('resolves a slug that is NOT the first scanned row (pagination, not Limit:1)', async () => {
    const r = await loginHandler(slugEvt('SLUG-B'));
    expect(r.statusCode).toBe(200);
    const body = JSON.parse(r.body);
    expect(body.tournament_id).toBe('tourB');
    expect(body.name).toBe('Bravo');
    expect(body.items).toHaveLength(1);
  });

  it('unknown slug → 404 with a clear message', async () => {
    const r = await loginHandler(slugEvt('NOPE'));
    expect(r.statusCode).toBe(404);
    expect(JSON.parse(r.body).message).toMatch(/link/i);
  });
});

describe('team-code login (Req 1.3b)', () => {
  it('valid code → token scoped to the team', async () => {
    const r = await loginHandler(loginEvt('CODE-ACTIVE'));
    expect(r.statusCode).toBe(200);
    const body = JSON.parse(r.body);
    expect(body.team.team_id).toBe('t1');
    const v = verifySessionToken(body.token, 'unit-secret');
    expect(v.valid).toBe(true);
    if (v.valid) { expect(v.claims.team_id).toBe('t1'); expect(v.claims.owner_id).toBe('o1'); }
  });

  it('team with no tournament can still log in', async () => {
    const r = await loginHandler(loginEvt('CODE-NOTOUR'));
    expect(r.statusCode).toBe(200);
  });

  it('archived tournament → refused (Req 9.1.4)', async () => {
    const r = await loginHandler(loginEvt('CODE-ARCHIVED'));
    expect(r.statusCode).toBe(403);
    expect(JSON.parse(r.body).message).toMatch(/archived/i);
  });

  it('unknown code → 401 (no leak)', async () => {
    const r = await loginHandler(loginEvt('NOPE'));
    expect(r.statusCode).toBe(401);
  });

  it('missing code → 400', async () => {
    const r = await loginHandler(loginEvt(''));
    expect(r.statusCode).toBe(400);
  });
});

describe('Lambda authorizer (Req 1.6)', () => {
  async function tokenFor(code: string) {
    return JSON.parse((await loginHandler(loginEvt(code))).body).token;
  }
  const arn = 'arn:aws:execute-api:us-east-1:123:api/prod/GET/v1/teams/mine';

  it('valid token → Allow + injects owner_id/team_id', async () => {
    const token = await tokenFor('CODE-ACTIVE');
    const res: any = await authorizerHandler({ headers: { Authorization: `Bearer ${token}` }, methodArn: arn } as any);
    expect(res.policyDocument.Statement[0].Effect).toBe('Allow');
    expect(res.context.owner_id).toBe('o1');
    expect(res.context.team_id).toBe('t1');
    expect(res.context.is_admin).toBe('false');
  });

  it('Allow policy covers the whole API stage, not just the first method (cached-policy fix)', async () => {
    // API Gateway caches the authorizer result per token and reuses it for every
    // route. The Allow must grant <api>/<stage>/*/* so a policy generated for
    // GET /teams/mine also permits GET /teams/{id}, /practice-matches, etc.
    const token = await tokenFor('CODE-ACTIVE');
    const res: any = await authorizerHandler({ headers: { Authorization: `Bearer ${token}` }, methodArn: arn } as any);
    const resource = res.policyDocument.Statement[0].Resource as string;
    expect(resource).toBe('arn:aws:execute-api:us-east-1:123:api/prod/*/*');
    // It must match a different method+path than the one that produced it.
    // IAM `*` matches any characters (including `/`), so model it as `.*`.
    const re = new RegExp('^' + resource.replace(/[.]/g, '\\.').replace(/\*/g, '.*') + '$');
    expect(re.test('arn:aws:execute-api:us-east-1:123:api/prod/GET/v1/teams/some-other-id')).toBe(true);
    expect(re.test('arn:aws:execute-api:us-east-1:123:api/prod/POST/v1/practice-matches')).toBe(true);
  });

  it('missing token → Deny', async () => {
    const res: any = await authorizerHandler({ headers: {}, methodArn: arn } as any);
    expect(res.policyDocument.Statement[0].Effect).toBe('Deny');
  });

  it('tampered/invalid token → Deny', async () => {
    const res: any = await authorizerHandler({ headers: { Authorization: 'Bearer abc.def' }, methodArn: arn } as any);
    expect(res.policyDocument.Statement[0].Effect).toBe('Deny');
  });
});

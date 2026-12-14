/**
 * Task 5.2 handler tests — routing, per-owner scoping (Req 2.5), create shape.
 * DynamoDB is mocked so these run offline. Run: npx vitest run tests/team-api
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

// ---- in-memory DynamoDB double -------------------------------------------
const store = {
  teams: new Map<string, any>(),
  agents: new Map<string, any>(),   // key `${team_id}#${position}`
};

const send = vi.fn(async (cmd: any) => {
  const name = cmd.constructor.__name || cmd.__type;
  const t = cmd.input.TableName;
  const isTeams = t?.includes('teams') || t === 'af-teams';

  switch (name) {
    case 'PutCommand': {
      if (isTeams) store.teams.set(cmd.input.Item.team_id, cmd.input.Item);
      else store.agents.set(`${cmd.input.Item.team_id}#${cmd.input.Item.position}`, cmd.input.Item);
      return {};
    }
    case 'GetCommand': {
      // Agents table Get uses a composite key {team_id, position}.
      if (cmd.input.Key.position !== undefined) {
        return { Item: store.agents.get(`${cmd.input.Key.team_id}#${cmd.input.Key.position}`) };
      }
      return { Item: store.teams.get(cmd.input.Key.team_id) };
    }
    case 'QueryCommand': {
      if (cmd.input.IndexName) {
        const owner = cmd.input.ExpressionAttributeValues[':o'];
        return { Items: [...store.teams.values()].filter((x) => x.owner_id === owner) };
      }
      const teamId = cmd.input.ExpressionAttributeValues[':t'];
      return { Items: [...store.agents.values()].filter((x) => x.team_id === teamId) };
    }
    case 'UpdateCommand': {
      if (isTeams) {
        const item = { ...store.teams.get(cmd.input.Key.team_id) };
        Object.assign(item, { updated_at: 'now' });
        store.teams.set(item.team_id, item);
        return { Attributes: item };
      }
      const key = `${cmd.input.Key.team_id}#${cmd.input.Key.position}`;
      const item = { ...(store.agents.get(key) || { team_id: cmd.input.Key.team_id, position: cmd.input.Key.position }) };
      const v = cmd.input.ExpressionAttributeValues || {};
      // slot ARN update
      if (':arn' in v) item.agentArn = v[':arn'];
      if (':id' in v) item.id = item.id || v[':id'];
      // fitness update
      if (':s' in v) item.lastFitnessStatus = v[':s'];
      if (':a' in v) item.lastFitnessAt = v[':a'];
      if (':e' in v) item.lastFitnessError = v[':e'];
      item.updatedAt = 'now';
      store.agents.set(key, item);
      return { Attributes: item };
    }
    default:
      return {};
  }
});

vi.mock('@aws-sdk/lib-dynamodb', () => {
  const tag = (n: string) => class { input: any; static __name = n; constructor(i: any) { this.input = i; (this as any).__type = n; } };
  return {
    DynamoDBDocumentClient: { from: () => ({ send }) },
    GetCommand: tag('GetCommand'),
    PutCommand: tag('PutCommand'),
    QueryCommand: tag('QueryCommand'),
    UpdateCommand: tag('UpdateCommand'),
  };
});
vi.mock('@aws-sdk/client-dynamodb', () => ({ DynamoDBClient: class {} }));

process.env.TEAMS_TABLE = 'af-teams';
process.env.AGENTS_TABLE = 'af-agents';

// import AFTER mocks + env
const { handler, __setProberForTests } = await import('../../lambda/team-api/index');

function evt(method: string, resource: string, opts: any = {}): any {
  return {
    httpMethod: method,
    resource,
    path: resource,
    pathParameters: opts.pathParameters || null,
    queryStringParameters: opts.query || null,
    body: opts.body ? JSON.stringify(opts.body) : null,
    requestContext: { authorizer: { owner_id: opts.owner ?? 'owner-A' } },
  };
}

beforeEach(() => { store.teams.clear(); store.agents.clear(); send.mockClear(); });

describe('auth', () => {
  it('401 without an owner identity', async () => {
    const r = await handler({ httpMethod: 'GET', resource: '/v1/teams/mine', requestContext: {} } as any);
    expect(r.statusCode).toBe(401);
  });
});

describe('create team (Req 2.1/2.8)', () => {
  it('creates a team with 5 slots + default formation + a team_code', async () => {
    const r = await handler(evt('POST', '/v1/teams', { body: { name: 'My Team' } }));
    expect(r.statusCode).toBe(201);
    const team = JSON.parse(r.body);
    expect(team.name).toBe('My Team');
    expect(team.formation).toBe('1-2-1');
    expect(team.owner_id).toBe('owner-A');
    expect(team.team_code).toMatch(/^[0-9A-F]{32}$/);
    // 5 agent slots created
    expect([...store.agents.values()].filter((a) => a.team_id === team.team_id)).toHaveLength(5);
  });

  it('rejects a bad formation', async () => {
    const r = await handler(evt('POST', '/v1/teams', { body: { name: 'X', formation: '4-4-2' } }));
    expect(r.statusCode).toBe(400);
  });
});

describe('list mine (Req 2.5 scoping)', () => {
  it('returns only the caller-owned teams', async () => {
    await handler(evt('POST', '/v1/teams', { owner: 'owner-A', body: { name: 'A-Team' } }));
    await handler(evt('POST', '/v1/teams', { owner: 'owner-B', body: { name: 'B-Team' } }));
    const r = await handler(evt('GET', '/v1/teams/mine', { owner: 'owner-A' }));
    const { items } = JSON.parse(r.body);
    expect(items).toHaveLength(1);
    expect(items[0].name).toBe('A-Team');
  });
});

describe('cross-owner access denied (Req 2.5)', () => {
  it('403 when reading another owner’s team', async () => {
    const created = JSON.parse(
      (await handler(evt('POST', '/v1/teams', { owner: 'owner-A', body: { name: 'Secret' } }))).body,
    );
    const r = await handler(evt('GET', '/v1/teams/{teamId}', {
      owner: 'owner-B', pathParameters: { teamId: created.team_id },
    }));
    expect(r.statusCode).toBe(403);
  });

  it('403 when editing another owner’s team', async () => {
    const created = JSON.parse(
      (await handler(evt('POST', '/v1/teams', { owner: 'owner-A', body: { name: 'Secret' } }))).body,
    );
    const r = await handler(evt('PUT', '/v1/teams/{teamId}', {
      owner: 'owner-B', pathParameters: { teamId: created.team_id }, body: { name: 'hijack' },
    }));
    expect(r.statusCode).toBe(403);
  });
});

describe('edit team + agent slot', () => {
  it('edits formation + cosmetics for the owner', async () => {
    const created = JSON.parse(
      (await handler(evt('POST', '/v1/teams', { body: { name: 'Editable' } }))).body,
    );
    const r = await handler(evt('PUT', '/v1/teams/{teamId}', {
      pathParameters: { teamId: created.team_id },
      body: { formation: '2-1-1', coach_name: 'Coach' },
    }));
    expect(r.statusCode).toBe(200);
  });

  it('sets a slot ARN and reports readiness via GET team', async () => {
    const created = JSON.parse(
      (await handler(evt('POST', '/v1/teams', { body: { name: 'Squad' } }))).body,
    );
    const ARN = 'arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/gk-abc';
    const put = await handler(evt('PUT', '/v1/agents/{agentId}', {
      pathParameters: { agentId: 'ignored' },
      body: { teamId: created.team_id, position: 0, agentArn: ARN },
    }));
    expect(put.statusCode).toBe(200);
    const get = await handler(evt('GET', '/v1/teams/{teamId}', {
      pathParameters: { teamId: created.team_id },
    }));
    const body = JSON.parse(get.body);
    expect(body.readiness.playable).toBe(false);     // only 1 of 5 filled
    expect(body.readiness.missing).toContain(4);
  });

  it('rejects a malformed ARN on slot update', async () => {
    const created = JSON.parse(
      (await handler(evt('POST', '/v1/teams', { body: { name: 'Squad2' } }))).body,
    );
    const r = await handler(evt('PUT', '/v1/agents/{agentId}', {
      pathParameters: { agentId: 'x' },
      body: { teamId: created.team_id, position: 1, agentArn: 'not-an-arn' },
    }));
    expect(r.statusCode).toBe(400);
  });
});

describe('fitness test route (Req 2.7)', () => {
  const ARN = 'arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/gk-abc';
  const okProber = {
    describe: async () => ({ status: 'READY', version: '4', endpointCount: 1 }),
    invoke: async () => JSON.stringify([{ commandType: 'GK_DISTRIBUTE', playerId: 0, parameters: {}, duration: 0 }]),
  };
  // Inject the mock prober via the module seam (NOT a handler arg — Lambda binds
  // the 2nd handler arg to `context`, which was the real UNREACHABLE bug).
  beforeEach(() => __setProberForTests(okProber as any));
  afterEach(() => __setProberForTests(null));

  async function seedTeamWithSlot(owner = 'owner-A') {
    const team = JSON.parse(
      (await handler(evt('POST', '/v1/teams', { owner, body: { name: 'FitTeam' } }))).body,
    );
    await handler(evt('PUT', '/v1/agents/{agentId}', {
      owner, pathParameters: { agentId: 'x' },
      body: { teamId: team.team_id, position: 0, agentArn: ARN },
    }));
    return team;
  }

  it('PASS on a reachable slot + persists last-fitness', async () => {
    const team = await seedTeamWithSlot();
    const r = await handler(evt('POST', '/v1/agents/{agentId}/test', {
      pathParameters: { agentId: 'x' }, body: { teamId: team.team_id, position: 0 },
    }));
    expect(r.statusCode).toBe(200);
    const body = JSON.parse(r.body);
    expect(body.success).toBe(true);
    expect(body.runtimeStatus).toBe('READY');
    // last-fitness recorded on the slot
    const slot = store.agents.get(`${team.team_id}#0`);
    expect(slot.lastFitnessStatus).toBe('PASS');
  });

  it('bad ARN slot → recorded FAIL (200 with success:false)', async () => {
    const team = JSON.parse(
      (await handler(evt('POST', '/v1/teams', { body: { name: 'BadFit' } }))).body,
    );
    // set an empty slot's ARN to nothing -> 400 no ARN; set invalid then force via store
    store.agents.set(`${team.team_id}#0`, { team_id: team.team_id, position: 0, agentArn: 'bogus' });
    const r = await handler(evt('POST', '/v1/agents/{agentId}/test', {
      pathParameters: { agentId: 'x' }, body: { teamId: team.team_id, position: 0 },
    }));
    expect(r.statusCode).toBe(200);
    expect(JSON.parse(r.body).success).toBe(false);
    expect(store.agents.get(`${team.team_id}#0`).lastFitnessStatus).toBe('FAIL');
  });

  it('403 for another owner', async () => {
    const team = await seedTeamWithSlot('owner-A');
    const r = await handler(evt('POST', '/v1/agents/{agentId}/test', {
      owner: 'owner-B', pathParameters: { agentId: 'x' }, body: { teamId: team.team_id, position: 0 },
    }));
    expect(r.statusCode).toBe(403);
  });

  it('400 when slot has no ARN', async () => {
    const team = JSON.parse(
      (await handler(evt('POST', '/v1/teams', { body: { name: 'Empty' } }))).body,
    );
    const r = await handler(evt('POST', '/v1/agents/{agentId}/test', {
      pathParameters: { agentId: 'x' }, body: { teamId: team.team_id, position: 0 },
    }));
    expect(r.statusCode).toBe(400);
  });
});

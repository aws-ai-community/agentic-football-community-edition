/**
 * Task 6.1 tests — admin-gated tournament creation. Non-admins blocked.
 * Run: npx vitest run tests/auth
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';

const puts: any[] = [];
const send = vi.fn(async (cmd: any) => { puts.push(cmd.input.Item); return {}; });

vi.mock('@aws-sdk/lib-dynamodb', () => {
  const tag = (n: string) => class { input: any; constructor(i: any) { this.input = i; } };
  return { DynamoDBDocumentClient: { from: () => ({ send }) }, PutCommand: tag('PutCommand') };
});
vi.mock('@aws-sdk/client-dynamodb', () => ({ DynamoDBClient: class {} }));

process.env.TOURNAMENTS_TABLE = 'af-tournaments';
const { handler, validateTournamentInput } = await import('../../lambda/admin-api/index');

function evt(auth: any, body: any = { name: 'AFC August' }): any {
  return {
    httpMethod: 'POST',
    resource: '/v1/admin/tournaments',
    body: JSON.stringify(body),
    requestContext: { authorizer: auth },
  };
}
const adminAuth = { claims: { sub: 'admin-1', 'cognito:groups': ['admin'] } };
const userAuth = { claims: { sub: 'user-1', 'cognito:groups': ['players'] } };
const playerAuth = { owner_id: 'owner-1', team_id: 'team-1' };

beforeEach(() => { puts.length = 0; send.mockClear(); });

describe('admin gate (Req 9.1.5)', () => {
  it('admin can create a tournament', async () => {
    const r = await handler(evt(adminAuth));
    expect(r.statusCode).toBe(201);
    const t = JSON.parse(r.body);
    expect(t.name).toBe('AFC August');
    expect(t.game_id).toBe('soccer');
    expect(t.status).toBe('registration');
    expect(t.event_code).toMatch(/^[A-Z0-9]{8}$/);
    expect(t.created_by).toBe('admin-1');
    expect(puts).toHaveLength(1);
  });

  it('non-admin Cognito user is blocked (403)', async () => {
    const r = await handler(evt(userAuth));
    expect(r.statusCode).toBe(403);
    expect(puts).toHaveLength(0);
  });

  it('team-code player is blocked (403)', async () => {
    const r = await handler(evt(playerAuth));
    expect(r.statusCode).toBe(403);
    expect(puts).toHaveLength(0);
  });

  it('unauthenticated is blocked (401)', async () => {
    const r = await handler(evt(undefined));
    expect(r.statusCode).toBe(401);
  });
});

describe('tournament validation', () => {
  it('requires a name', () => {
    expect(validateTournamentInput({}).ok).toBe(false);
    expect(validateTournamentInput({ name: '' }).ok).toBe(false);
  });
  it('rejects a bad max_teams', () => {
    expect(validateTournamentInput({ name: 'X', max_teams: 1 }).ok).toBe(false);
  });
  it('defaults game_id soccer + open_play format', () => {
    const v = validateTournamentInput({ name: 'Cup' });
    expect(v.ok).toBe(true);
    expect(v.value.game_id).toBe('soccer');
    expect(v.value.format).toBe('open_play');
  });
});

/**
 * Task 6.1/6.2 tests — principal resolution + admin guard, and team-code
 * session-token mint/verify. Run: npx vitest run tests/auth
 */
import { describe, it, expect } from 'vitest';
import { getPrincipal, requireAdmin, ADMIN_GROUP } from '../../lambda/auth/principal';
import {
  mintSessionToken, verifySessionToken, DEFAULT_TTL_SECONDS,
} from '../../lambda/auth/session-token';

// ---- 6.1 principal + admin guard -----------------------------------------
function cognitoEvent(sub: string, groups?: string[]): any {
  const claims: any = { sub };
  if (groups) claims['cognito:groups'] = groups;
  return { requestContext: { authorizer: { claims } } };
}
function teamCodeEvent(owner: string, teamId: string): any {
  return { requestContext: { authorizer: { owner_id: owner, team_id: teamId, is_admin: 'false' } } };
}
// The dual-mode custom authorizer (G1) injects a FLAT string context for the
// Cognito path too (owner_id=sub, is_admin, comma-joined groups).
function customCognitoEvent(sub: string, groups: string[]): any {
  return {
    requestContext: {
      authorizer: {
        owner_id: sub, sub,
        is_admin: String(groups.includes(ADMIN_GROUP)),
        groups: groups.join(','),
      },
    },
  };
}

describe('getPrincipal', () => {
  it('reads a Cognito admin (array groups)', () => {
    const p = getPrincipal(cognitoEvent('sub-1', [ADMIN_GROUP]))!;
    expect(p.ownerId).toBe('sub-1');
    expect(p.isAdmin).toBe(true);
    expect(p.teamId).toBeNull();
  });
  it('reads a Cognito admin (bracketed string groups)', () => {
    const p = getPrincipal(cognitoEvent('sub-2', ['admin'] as any))!;
    expect(p.isAdmin).toBe(true);
    // simulate Cognito bracketed serialisation
    const p2 = getPrincipal({ requestContext: { authorizer: { claims: { sub: 's', 'cognito:groups': '[admin]' } } } } as any)!;
    expect(p2.isAdmin).toBe(true);
  });
  it('non-admin Cognito user', () => {
    const p = getPrincipal(cognitoEvent('sub-3', ['players']))!;
    expect(p.isAdmin).toBe(false);
  });
  it('reads a team-code player principal', () => {
    const p = getPrincipal(teamCodeEvent('owner-x', 'team-x'))!;
    expect(p.ownerId).toBe('owner-x');
    expect(p.teamId).toBe('team-x');
    expect(p.isAdmin).toBe(false);
  });
  it('reads a Cognito ADMIN via the dual-mode custom authorizer (G1 flat context)', () => {
    const p = getPrincipal(customCognitoEvent('sub-admin', [ADMIN_GROUP, 'x']))!;
    expect(p.ownerId).toBe('sub-admin');
    expect(p.isAdmin).toBe(true);
    expect(p.groups).toEqual([ADMIN_GROUP, 'x']);
    expect(p.teamId).toBeNull();
  });
  it('reads a non-admin Cognito user via the dual-mode custom authorizer', () => {
    const p = getPrincipal(customCognitoEvent('sub-user', ['players']))!;
    expect(p.isAdmin).toBe(false);
    expect(p.groups).toEqual(['players']);
  });
  it('requireAdmin allows the dual-mode Cognito admin (G1)', () => {
    const r = requireAdmin(customCognitoEvent('sub-admin', [ADMIN_GROUP]));
    expect(r.ok).toBe(true);
  });
  it('null without an authorizer', () => {
    expect(getPrincipal({} as any)).toBeNull();
    expect(getPrincipal({ requestContext: {} } as any)).toBeNull();
  });
});

describe('requireAdmin (Req 1.6 / 9.1.5)', () => {
  it('allows an admin', () => {
    const r = requireAdmin(cognitoEvent('sub-1', [ADMIN_GROUP]));
    expect(r.ok).toBe(true);
  });
  it('blocks a non-admin with 403', () => {
    const r = requireAdmin(cognitoEvent('sub-3', ['players']));
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.statusCode).toBe(403);
  });
  it('blocks a team-code player with 403', () => {
    const r = requireAdmin(teamCodeEvent('owner-x', 'team-x'));
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.statusCode).toBe(403);
  });
  it('401 with no principal', () => {
    const r = requireAdmin({} as any);
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.statusCode).toBe(401);
  });
});

// ---- 6.2 session token ----------------------------------------------------
const SECRET = 'test-signing-secret';

describe('session token mint/verify', () => {
  it('round-trips valid claims', () => {
    const tok = mintSessionToken({ team_id: 't1', owner_id: 'o1', tournament_id: 'tour1' }, SECRET);
    const r = verifySessionToken(tok, SECRET);
    expect(r.valid).toBe(true);
    if (r.valid) {
      expect(r.claims.team_id).toBe('t1');
      expect(r.claims.owner_id).toBe('o1');
      expect(r.claims.exp - r.claims.iat).toBe(DEFAULT_TTL_SECONDS);
    }
  });

  it('defaults to a 24h player session (good UX for event-long team codes)', () => {
    expect(DEFAULT_TTL_SECONDS).toBe(24 * 60 * 60);
    const tok = mintSessionToken({ team_id: 't1', owner_id: 'o1' }, SECRET);
    const r = verifySessionToken(tok, SECRET);
    expect(r.valid).toBe(true);
    if (r.valid) expect(r.claims.exp - r.claims.iat).toBe(86400);
  });

  it('honours an explicit ttl override', () => {
    const twoDays = 48 * 60 * 60;
    const tok = mintSessionToken({ team_id: 't1', owner_id: 'o1' }, SECRET, twoDays);
    const r = verifySessionToken(tok, SECRET);
    expect(r.valid).toBe(true);
    if (r.valid) expect(r.claims.exp - r.claims.iat).toBe(twoDays);
  });

  it('rejects a tampered payload', () => {
    const tok = mintSessionToken({ team_id: 't1', owner_id: 'o1' }, SECRET);
    const [, sig] = tok.split('.');
    const forged = `${Buffer.from(JSON.stringify({ team_id: 'HACK', owner_id: 'o1', iat: 0, exp: 9e9 })).toString('base64url')}.${sig}`;
    expect(verifySessionToken(forged, SECRET).valid).toBe(false);
  });

  it('rejects a wrong secret', () => {
    const tok = mintSessionToken({ team_id: 't1', owner_id: 'o1' }, SECRET);
    expect(verifySessionToken(tok, 'other-secret').valid).toBe(false);
  });

  it('rejects an expired token', () => {
    let t = 1000;
    const tok = mintSessionToken({ team_id: 't1', owner_id: 'o1' }, SECRET, 60, () => t);
    t = 1000 + 61;   // past expiry
    const r = verifySessionToken(tok, SECRET, () => t);
    expect(r.valid).toBe(false);
    if (!r.valid) expect(r.reason).toBe('expired');
  });

  it('rejects malformed tokens', () => {
    expect(verifySessionToken('', SECRET).valid).toBe(false);
    expect(verifySessionToken('no-dot', SECRET).valid).toBe(false);
    expect(verifySessionToken('a.b.c', SECRET).valid).toBe(false);
  });
});

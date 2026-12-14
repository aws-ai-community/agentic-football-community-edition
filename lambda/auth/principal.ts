/**
 * Task 6.1/6.2 — request principal + admin guard (pure, testable).
 *
 * Two auth tiers (Req 1.3):
 *   a. Admin  — Cognito user-pool JWT; membership of the `admin` group appears in
 *      the `cognito:groups` claim. Admins manage tournaments/teams.
 *   b. Player — team-code session; a Lambda authorizer (Task 6.2) injects
 *      `owner_id` + `team_id` into the request-authorizer context.
 *
 * `getPrincipal` reads whichever is present. `requireAdmin` gates admin-only
 * mutations (Req 1.6 / 9.1.5): a non-admin caller is refused.
 */

export interface Principal {
  ownerId: string | null;   // Cognito sub (admin) OR team owner id (player)
  isAdmin: boolean;
  teamId: string | null;    // set for team-code sessions
  groups: string[];
}

export const ADMIN_GROUP = 'admin';

/** APIGW event shape we read (kept loose to avoid a hard aws-lambda dep here). */
export interface AuthedEvent {
  requestContext?: {
    authorizer?: {
      // Native Cognito user-pool authorizer (admin-only routes):
      claims?: Record<string, unknown>;
      // Custom REQUEST authorizer context (team-code OR Cognito path, G1).
      // Values are strings over the wire.
      owner_id?: string;
      team_id?: string;
      is_admin?: string;
      groups?: string;   // comma-joined (Cognito path)
      sub?: string;
    };
  };
}

function parseGroups(claims: Record<string, unknown> | undefined): string[] {
  if (!claims) return [];
  const g = claims['cognito:groups'];
  if (Array.isArray(g)) return g.map(String);
  if (typeof g === 'string') {
    // Cognito may serialise groups as "[admin]" or "admin,other" depending on path.
    return g.replace(/^\[|\]$/g, '').split(/[,\s]+/).filter(Boolean);
  }
  return [];
}

export function getPrincipal(event: AuthedEvent): Principal | null {
  const auth = event.requestContext?.authorizer;
  if (!auth) return null;

  // Native Cognito user-pool authorizer path (nested claims object).
  if (auth.claims && typeof auth.claims.sub === 'string') {
    const groups = parseGroups(auth.claims);
    return {
      ownerId: auth.claims.sub as string,
      isAdmin: groups.includes(ADMIN_GROUP),
      teamId: null,
      groups,
    };
  }

  // Custom REQUEST authorizer path (flat string context) — used by the dual-mode
  // authorizer for both team-code players and Cognito admins (G1).
  if (auth.owner_id) {
    const groups = auth.groups ? auth.groups.split(/[,\s]+/).filter(Boolean) : [];
    return {
      ownerId: auth.owner_id,
      isAdmin: auth.is_admin === 'true' || groups.includes(ADMIN_GROUP),
      teamId: auth.team_id ?? null,
      groups,
    };
  }

  return null;
}

/**
 * Resolve the principal and require admin. Returns the principal on success, or
 * a `{ statusCode, body }` error the caller should return directly.
 */
export function requireAdmin(event: AuthedEvent):
  | { ok: true; principal: Principal }
  | { ok: false; statusCode: number; error: string } {
  const p = getPrincipal(event);
  if (!p) return { ok: false, statusCode: 401, error: 'unauthorized' };
  if (!p.isAdmin) return { ok: false, statusCode: 403, error: 'admin privileges required' };
  return { ok: true, principal: p };
}

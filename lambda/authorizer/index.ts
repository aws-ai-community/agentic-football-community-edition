/**
 * Task 6.2 + G1 — dual-mode player/admin REQUEST authorizer.
 *
 * Accepts EITHER credential on the same routes and injects a uniform principal
 * context that `getPrincipal` (lambda/auth/principal.ts) reads:
 *
 *   a. **Team-code session token** (HMAC, minted by /teams/login) →
 *      Allow with { owner_id, team_id, is_admin:"false" }. Owner-scoped player.
 *   b. **Cognito id token** (JWT, admin sign-in) → verified against the User
 *      Pool JWKS → Allow with { owner_id:<sub>, is_admin, groups, sub }.
 *
 * This lets a team-code player use the player-facing routes (teams, agents,
 * practice-matches, matches, …) — closing gap G1 — while admins (Cognito) keep
 * full access on the same routes. An invalid/expired credential → Deny (401).
 *
 * Cognito verification is enabled only when USER_POOL_ID + USER_POOL_CLIENT_ID
 * are set; otherwise the authorizer is team-code-only (backward compatible).
 */

import type {
  APIGatewayRequestAuthorizerEvent,
  APIGatewayAuthorizerResult,
} from 'aws-lambda';

import { verifySessionToken } from '../auth/session-token';

const SESSION_SECRET = process.env.SESSION_SECRET as string;
const USER_POOL_ID = process.env.USER_POOL_ID || '';
const USER_POOL_CLIENT_ID = process.env.USER_POOL_CLIENT_ID || '';
const ADMIN_GROUP = 'admin';

// Lazily build the Cognito verifier once (it caches JWKS). Constructed only when
// the pool env is present so the module stays usable in team-code-only tests.
let cognitoVerifier: { verify(token: string): Promise<Record<string, unknown>> } | null = null;
function getCognitoVerifier() {
  if (cognitoVerifier || !USER_POOL_ID || !USER_POOL_CLIENT_ID) return cognitoVerifier;
  // eslint-disable-next-line @typescript-eslint/no-var-requires
  const { CognitoJwtVerifier } = require('aws-jwt-verify');
  cognitoVerifier = CognitoJwtVerifier.create({
    userPoolId: USER_POOL_ID,
    clientId: USER_POOL_CLIENT_ID,
    tokenUse: 'id',            // the SPA sends the id token (carries cognito:groups + email)
  });
  return cognitoVerifier;
}

function policy(
  principalId: string,
  effect: 'Allow' | 'Deny',
  resource: string,
  context?: Record<string, string>,
): APIGatewayAuthorizerResult {
  return {
    principalId,
    policyDocument: {
      Version: '2012-10-17',
      Statement: [{ Action: 'execute-api:Invoke', Effect: effect, Resource: resource }],
    },
    context,
  };
}

/**
 * Widen a specific method ARN to cover the whole API stage.
 *
 * API Gateway caches an authorizer result per token (authorizerResultTtl > 0),
 * then reuses it for EVERY route the caller hits. If the policy's Resource is
 * the exact method ARN of the first request (e.g. .../GET/v1/teams/mine), every
 * other route (GET /teams/{id}, /practice-matches, /matches, …) is denied with
 * "no identity-based policy allows execute-api:Invoke" — a 403 that CloudFront
 * then serves as index.html. Granting the whole stage (method and path both
 * wildcarded) lets one cached Allow cover every route for the principal.
 *
 * Method ARN shape:
 *   arn:aws:execute-api:<region>:<acct>:<apiId>/<stage>/<METHOD>/<path...>
 */
function stageWildcard(methodArn: string): string {
  const parts = methodArn.split(':');
  // parts[5] = "<apiId>/<stage>/<METHOD>/<resource-path>"
  const apiPart = parts[5] ?? '';
  const [apiId, stage] = apiPart.split('/');
  if (!apiId || !stage) return methodArn; // malformed — fail safe to exact ARN
  return `${parts.slice(0, 5).join(':')}:${apiId}/${stage}/*/*`;
}

function bearer(event: APIGatewayRequestAuthorizerEvent): string | null {
  const h = event.headers || {};
  const raw = h.Authorization || h.authorization || '';
  const m = /^Bearer\s+(.+)$/i.exec(raw);
  return m ? m[1].trim() : null;
}

function groupsOf(claims: Record<string, unknown>): string[] {
  const g = claims['cognito:groups'];
  if (Array.isArray(g)) return g.map(String);
  if (typeof g === 'string') return g.replace(/^\[|\]$/g, '').split(/[,\s]+/).filter(Boolean);
  return [];
}

export const handler = async (
  event: APIGatewayRequestAuthorizerEvent,
): Promise<APIGatewayAuthorizerResult> => {
  const token = bearer(event);
  const resource = event.methodArn || '*';

  if (!token) return policy('anonymous', 'Deny', resource);

  // Allow policies grant the whole API stage (see stageWildcard) so a cached
  // result covers every route, not just the first one the caller hit.
  const allowResource = stageWildcard(resource);

  // 1) Team-code session token (HMAC) — the common player path.
  const r = verifySessionToken(token, SESSION_SECRET);
  if (r.valid) {
    return policy(r.claims.owner_id, 'Allow', allowResource, {
      owner_id: r.claims.owner_id,
      team_id: r.claims.team_id,
      tournament_id: r.claims.tournament_id ?? '',
      is_admin: 'false',
    });
  }

  // 2) Cognito id token (admin) — verified against the User Pool JWKS.
  const verifier = getCognitoVerifier();
  if (verifier) {
    try {
      const claims = await verifier.verify(token);
      const sub = String(claims.sub ?? '');
      if (sub) {
        const groups = groupsOf(claims);
        return policy(sub, 'Allow', allowResource, {
          owner_id: sub,
          sub,
          is_admin: String(groups.includes(ADMIN_GROUP)),
          groups: groups.join(','),
        });
      }
    } catch {
      // fall through to Deny
    }
  }

  return policy('anonymous', 'Deny', resource);
};

/**
 * Task 6.2 — short-lived signed session token for team-code player sessions.
 *
 * After a player logs in with a valid team code (against an active tournament),
 * the server mints a compact HMAC-signed token carrying `{team_id, owner_id}`
 * and an expiry. The Lambda authorizer verifies it on every player request and
 * injects the scope into the request context. No username/password (Req 1.3b).
 *
 * Format: base64url(payloadJson) + "." + base64url(hmacSha256(payloadJson)).
 * The signing secret is provided by the caller (from an env var in Lambda), so
 * this module is pure and unit-testable.
 */

import { createHmac, timingSafeEqual } from 'crypto';

export interface SessionClaims {
  team_id: string;
  owner_id: string;
  tournament_id?: string | null;
  iat: number;   // issued-at (epoch seconds)
  exp: number;   // expiry (epoch seconds)
}

// Player session lifetime. Team codes are low-risk, shared, event-scoped
// credentials, so a long session is the right UX (players shouldn't be logged
// out mid-tournament). Defaults to 24h; override with SESSION_TTL_SECONDS
// (e.g. 172800 for 48h). Falls back to 24h if the env var is unset/invalid.
const DAY_SECONDS = 24 * 60 * 60;
function ttlFromEnv(): number {
  const raw = process.env.SESSION_TTL_SECONDS;
  const n = raw ? Number(raw) : NaN;
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : DAY_SECONDS;
}
export const DEFAULT_TTL_SECONDS = ttlFromEnv();   // 24h player session (configurable)

function b64url(buf: Buffer): string {
  return buf.toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}
function b64urlDecode(s: string): Buffer {
  const pad = s.length % 4 === 0 ? '' : '='.repeat(4 - (s.length % 4));
  return Buffer.from(s.replace(/-/g, '+').replace(/_/g, '/') + pad, 'base64');
}

function sign(payloadB64: string, secret: string): string {
  return b64url(createHmac('sha256', secret).update(payloadB64).digest());
}

export function mintSessionToken(
  claims: Omit<SessionClaims, 'iat' | 'exp'>,
  secret: string,
  ttlSeconds: number = DEFAULT_TTL_SECONDS,
  now: () => number = () => Math.floor(Date.now() / 1000),
): string {
  const iat = now();
  const full: SessionClaims = { ...claims, iat, exp: iat + ttlSeconds };
  const payloadB64 = b64url(Buffer.from(JSON.stringify(full), 'utf-8'));
  return `${payloadB64}.${sign(payloadB64, secret)}`;
}

export type VerifyResult =
  | { valid: true; claims: SessionClaims }
  | { valid: false; reason: string };

export function verifySessionToken(
  token: string,
  secret: string,
  now: () => number = () => Math.floor(Date.now() / 1000),
): VerifyResult {
  if (!token || typeof token !== 'string' || !token.includes('.')) {
    return { valid: false, reason: 'malformed token' };
  }
  const [payloadB64, sig] = token.split('.', 2);
  const expected = sign(payloadB64, secret);
  // constant-time compare
  const a = Buffer.from(sig);
  const b = Buffer.from(expected);
  if (a.length !== b.length || !timingSafeEqual(a, b)) {
    return { valid: false, reason: 'bad signature' };
  }
  let claims: SessionClaims;
  try {
    claims = JSON.parse(b64urlDecode(payloadB64).toString('utf-8'));
  } catch {
    return { valid: false, reason: 'unparseable payload' };
  }
  if (typeof claims.exp !== 'number' || now() >= claims.exp) {
    return { valid: false, reason: 'expired' };
  }
  if (!claims.team_id || !claims.owner_id) {
    return { valid: false, reason: 'missing scope' };
  }
  return { valid: true, claims };
}

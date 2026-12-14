/**
 * Task 10A.4 — read the caller's Cognito groups from their JWT to gate admin UI.
 *
 * The admin console is admin-only (Req 6.1.5 / 9.1.5). The backend enforces this
 * via `requireAdmin` (the real security boundary); the frontend gate is just UX
 * — hide admin views from non-admins. We decode the `cognito:groups` claim from
 * the id token (no verification needed client-side; the server verifies).
 */

export const ADMIN_GROUP = 'admin';

/** Decode a JWT payload (base64url) without verifying — client-side UX only. */
export function decodeJwtPayload(jwt: string): Record<string, unknown> | null {
  try {
    const part = jwt.split('.')[1];
    if (!part) return null;
    const b64 = part.replace(/-/g, '+').replace(/_/g, '/');
    const pad = b64.length % 4 === 0 ? '' : '='.repeat(4 - (b64.length % 4));
    // Browsers provide atob; the Node/test runtime falls back to Buffer, which
    // isn't in the frontend's DOM typings — reach it dynamically to stay typed.
    const g = globalThis as unknown as {
      atob?: (s: string) => string;
      Buffer?: { from(s: string, enc: string): { toString(enc: string): string } };
    };
    const json = typeof g.atob === 'function'
      ? g.atob(b64 + pad)
      : g.Buffer!.from(b64 + pad, 'base64').toString('utf-8');
    return JSON.parse(json);
  } catch {
    return null;
  }
}

export function groupsFromToken(jwt: string): string[] {
  const payload = decodeJwtPayload(jwt);
  const g = payload?.['cognito:groups'];
  if (Array.isArray(g)) return g.map(String);
  if (typeof g === 'string') return g.replace(/^\[|\]$/g, '').split(/[,\s]+/).filter(Boolean);
  return [];
}

export function isAdminToken(jwt: string): boolean {
  return groupsFromToken(jwt).includes(ADMIN_GROUP);
}

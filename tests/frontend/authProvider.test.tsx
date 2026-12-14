/**
 * AuthProvider dual-session behavior (team-code login live fix).
 *
 * Covers the two bugs behind "after inputting the team code it still shows the
 * user and password":
 *   1. On init, a stored team-code (player) session is preferred over any
 *      lingering Cognito (admin) session — it must NOT be shadowed.
 *   2. loginWithTeamCode establishes an authenticated player session in-app
 *      (no full-page reload), so AppContent flips to the authenticated app.
 *
 * Run: npx vitest run tests/frontend/authProvider.test.tsx
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, act } from '@testing-library/react';

// --- mock config (avoids a real /aws-exports.json fetch) -------------------
vi.mock('../../frontend/src/config', () => ({
  loadConfig: vi.fn(async () => ({
    region: 'us-east-1',
    Auth: { Cognito: { userPoolId: 'us-east-1_test', userPoolClientId: 'client' } },
    API: { REST: { RestApi: { endpoint: 'https://example.test/api/v1' } } },
  })),
  getConfig: () => null,
}));

// --- mock the graphql client bridge ----------------------------------------
vi.mock('../../frontend/src/services/graphqlClient', () => ({
  setAuthTokenGetter: vi.fn(),
}));

// --- controllable Cognito mock ---------------------------------------------
// getCurrentUser() returns a "valid admin" session so we can prove the player
// session still wins on init.
const validAdminSession = {
  isValid: () => true,
  getIdToken: () => ({ decodePayload: () => ({ email: 'admin@x.test', sub: 'admin-sub' }), getJwtToken: () => 'admin-jwt' }),
};
const cognitoUser = {
  getSession: (cb: (e: Error | null, s: any) => void) => cb(null, validAdminSession),
  signOut: vi.fn(),
  globalSignOut: vi.fn(),
};
let currentUser: any = cognitoUser;
vi.mock('amazon-cognito-identity-js', () => ({
  CognitoUserPool: class {
    getCurrentUser() { return currentUser; }
  },
  CognitoUserSession: class {},
}));

const { AuthProvider, useAuth } = await import('../../frontend/src/contexts/AuthProvider');

const PLAYER_SESSION_KEY = 'af-player-session';
const playerSession = { token: 'team-code-token', team: { team_id: 't1', name: 'Rovers', formation: '1-2-1' } };

// Small probe component that surfaces auth state + a login trigger.
function Probe() {
  const { sessionKind, isAuthenticated, team, loginWithTeamCode } = useAuth();
  return (
    <div>
      <span data-testid="kind">{sessionKind ?? 'none'}</span>
      <span data-testid="authed">{String(isAuthenticated)}</span>
      <span data-testid="team">{team?.name ?? ''}</span>
      <button onClick={() => loginWithTeamCode(playerSession)}>login</button>
    </div>
  );
}

beforeEach(() => {
  localStorage.clear();
  currentUser = cognitoUser;
  cognitoUser.signOut.mockClear();
});

describe('AuthProvider dual session', () => {
  it('prefers a stored player session over a valid Cognito session on init', async () => {
    localStorage.setItem(PLAYER_SESSION_KEY, JSON.stringify(playerSession));
    render(<AuthProvider><Probe /></AuthProvider>);
    await waitFor(() => expect(screen.getByTestId('kind').textContent).toBe('player'));
    expect(screen.getByTestId('authed').textContent).toBe('true');
    expect(screen.getByTestId('team').textContent).toBe('Rovers');
  });

  it('falls back to the Cognito (admin) session when no player session is stored', async () => {
    render(<AuthProvider><Probe /></AuthProvider>);
    await waitFor(() => expect(screen.getByTestId('kind').textContent).toBe('admin'));
    expect(screen.getByTestId('authed').textContent).toBe('true');
  });

  it('loginWithTeamCode authenticates in-app and clears any Cognito session', async () => {
    render(<AuthProvider><Probe /></AuthProvider>);
    // Starts as admin (valid Cognito session, no player session stored).
    await waitFor(() => expect(screen.getByTestId('kind').textContent).toBe('admin'));

    await act(async () => { screen.getByText('login').click(); });

    await waitFor(() => expect(screen.getByTestId('kind').textContent).toBe('player'));
    expect(screen.getByTestId('authed').textContent).toBe('true');
    expect(screen.getByTestId('team').textContent).toBe('Rovers');
    // Player session persisted for reloads.
    expect(localStorage.getItem(PLAYER_SESSION_KEY)).toContain('team-code-token');
    // Lingering Cognito session was locally signed out so it can't shadow later.
    expect(cognitoUser.signOut).toHaveBeenCalled();
  });
});

// Build a team-code-shaped token (base64url(payload).sig) with a given exp.
function tokenWithExp(expSec: number): string {
  const payload = { team_id: 't1', owner_id: 't1', iat: 0, exp: expSec };
  const b64 = btoa(JSON.stringify(payload)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  return `${b64}.sig`;
}

describe('AuthProvider player-session expiry (24h token lifetime)', () => {
  it('drops an EXPIRED stored session on load → app shows login (no dead session)', async () => {
    // No Cognito user, so only the stored player session could authenticate.
    currentUser = null;
    const expired = { token: tokenWithExp(1), team: playerSession.team }; // exp in 1970
    localStorage.setItem(PLAYER_SESSION_KEY, JSON.stringify(expired));

    render(<AuthProvider><Probe /></AuthProvider>);
    await waitFor(() => expect(screen.getByTestId('kind').textContent).toBe('none'));
    expect(screen.getByTestId('authed').textContent).toBe('false');
    // The dead token is purged so it can't keep 401-ing on every API call.
    expect(localStorage.getItem(PLAYER_SESSION_KEY)).toBeNull();
  });

  it('restores a still-valid stored session (exp in the future)', async () => {
    currentUser = null;
    const future = { token: tokenWithExp(Math.floor(Date.now() / 1000) + 3600), team: playerSession.team };
    localStorage.setItem(PLAYER_SESSION_KEY, JSON.stringify(future));

    render(<AuthProvider><Probe /></AuthProvider>);
    await waitFor(() => expect(screen.getByTestId('kind').textContent).toBe('player'));
    expect(screen.getByTestId('authed').textContent).toBe('true');
    expect(localStorage.getItem(PLAYER_SESSION_KEY)).not.toBeNull();
  });
});

import { createContext, useContext, useState, useEffect, useCallback, useRef, type ReactNode } from 'react';
import {
  CognitoUserPool,
  CognitoUserSession,
} from 'amazon-cognito-identity-js';
import { loadConfig } from '../config';
import { setAuthTokenGetter } from '../services/graphqlClient';

export interface AuthUser {
  email: string;
  sub: string;
  [key: string]: string;
}

/** Which credential the current session is using. */
export type SessionKind = 'admin' | 'player' | null;

/** A team-code player session (stored locally; the team code is the secret). */
export interface PlayerSession {
  token: string;                 // HMAC team-code session token (sent as Bearer)
  team: { team_id: string; name: string; formation?: string };
}

const PLAYER_SESSION_KEY = 'af-player-session';

/**
 * Read the `exp` (epoch seconds) from a team-code session token without
 * verifying its signature — that's the server's job. The token is
 * `base64url(payloadJson).base64url(sig)`; we only need to know whether it has
 * already expired so we don't restore a dead session and show the user API
 * errors instead of a clean "please sign in again".
 */
function tokenExpirySeconds(token: string): number | null {
  try {
    const payloadB64 = token.split('.', 1)[0];
    const json = atob(payloadB64.replace(/-/g, '+').replace(/_/g, '/'));
    const claims = JSON.parse(json);
    return typeof claims.exp === 'number' ? claims.exp : null;
  } catch {
    return null;
  }
}

/** True once the stored token's expiry has passed (with a small clock skew). */
function isTokenExpired(token: string): boolean {
  const exp = tokenExpirySeconds(token);
  if (exp === null) return false;              // can't tell → let the server decide
  const nowSec = Math.floor(Date.now() / 1000);
  return nowSec >= exp - 30;                   // 30s skew guard
}

function clearStoredPlayerSession(): void {
  try { localStorage.removeItem(PLAYER_SESSION_KEY); } catch { /* ignore */ }
}

function loadStoredPlayerSession(): PlayerSession | null {
  try {
    const raw = localStorage.getItem(PLAYER_SESSION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed.token === 'string' && parsed.team?.team_id) {
      // A 24h-expired token is dead: drop it so the app shows the login page
      // (where the player re-enters the same code to get a fresh session)
      // rather than restoring a session whose every API call 401s.
      if (isTokenExpired(parsed.token)) {
        clearStoredPlayerSession();
        return null;
      }
      return parsed;
    }
  } catch { /* ignore */ }
  return null;
}

interface AuthContextValue {
  user: AuthUser | null;
  /** 'admin' (Cognito) | 'player' (team code) | null when signed out. */
  sessionKind: SessionKind;
  /** For a player session, the team the code belongs to. */
  team: PlayerSession['team'] | null;
  isAuthenticated: boolean;
  isLoading: boolean;
  signOut: () => Promise<void>;
  /** Returns the Bearer token for the active session (Cognito id token or team-code token). */
  getAccessToken: () => Promise<string>;
  /** Establish a player session from a team-code login result. */
  loginWithTeamCode: (session: PlayerSession) => void;
  changePassword: (oldPassword: string, newPassword: string) => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

function extractUserFromSession(session: CognitoUserSession): AuthUser {
  const idToken = session.getIdToken();
  const payload = idToken.decodePayload();

  const user: AuthUser = {
    email: payload['email'] ?? '',
    sub: payload['sub'] ?? '',
  };

  for (const key of Object.keys(payload)) {
    if (key.startsWith('custom:')) {
      user[key] = payload[key];
    }
  }

  return user;
}

interface AuthProviderProps {
  children: ReactNode;
}

export function AuthProvider({ children }: AuthProviderProps) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [playerSession, setPlayerSession] = useState<PlayerSession | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const userPoolRef = useRef<CognitoUserPool | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function init() {
      try {
        const config = await loadConfig();
        const pool = new CognitoUserPool({
          UserPoolId: config.Auth.Cognito.userPoolId,
          ClientId: config.Auth.Cognito.userPoolClientId,
        });
        userPoolRef.current = pool;

        // A stored team-code (player) session takes precedence: it's the most
        // recent explicit sign-in and must not be shadowed by a lingering
        // Cognito (admin) session from an earlier login on this browser.
        const stored = loadStoredPlayerSession();
        if (stored) {
          if (!cancelled) {
            setPlayerSession(stored);
            setIsLoading(false);
          }
          return;
        }

        const cognitoUser = pool.getCurrentUser();
        if (!cognitoUser) {
          if (!cancelled) setIsLoading(false);
          return;
        }

        cognitoUser.getSession((err: Error | null, session: CognitoUserSession | null) => {
          if (cancelled) return;
          if (err || !session || !session.isValid()) {
            setUser(null);
          } else {
            setUser(extractUserFromSession(session));
          }
          setIsLoading(false);
        });
      } catch {
        if (!cancelled) {
          setPlayerSession(loadStoredPlayerSession());
          setIsLoading(false);
        }
      }
    }

    init();
    return () => { cancelled = true; };
  }, []);

  const loginWithTeamCode = useCallback((session: PlayerSession): void => {
    // Clear any lingering Cognito (admin) session so it can't shadow the player
    // session on a later reload. Local sign-out only; no network round-trip.
    try {
      const cognitoUser = userPoolRef.current?.getCurrentUser();
      cognitoUser?.signOut();
    } catch { /* ignore */ }
    setUser(null);
    try { localStorage.setItem(PLAYER_SESSION_KEY, JSON.stringify(session)); } catch { /* ignore */ }
    setPlayerSession(session);
  }, []);

  const signOut = useCallback(async (): Promise<void> => {
    // Clear a player (team-code) session if present.
    if (playerSession) {
      clearStoredPlayerSession();
      setPlayerSession(null);
      return;
    }

    const pool = userPoolRef.current;
    const cognitoUser = pool?.getCurrentUser();
    if (!cognitoUser) {
      setUser(null);
      return;
    }

    try {
      await new Promise<void>((resolve, reject) => {
        cognitoUser.globalSignOut({
          onSuccess: () => resolve(),
          onFailure: (err: Error) => reject(err),
        });
      });
    } catch {
      // Global sign-out failed (expired session, network error, etc.)
      // Fall back to local sign-out which clears local storage
      cognitoUser.signOut();
    }

    setUser(null);
  }, [playerSession]);

  const getAccessToken = useCallback(async (): Promise<string> => {
    // Player (team-code) session: the stored token IS the Bearer credential.
    if (playerSession) return playerSession.token;

    const pool = userPoolRef.current;
    if (!pool) throw new Error('Auth not initialized');
    const cognitoUser = pool.getCurrentUser();
    if (!cognitoUser) {
      throw new Error('No authenticated user');
    }

    return new Promise<string>((resolve, reject) => {
      cognitoUser.getSession((err: Error | null, session: CognitoUserSession | null) => {
        if (err || !session || !session.isValid()) {
          reject(err ?? new Error('Session is invalid'));
          return;
        }
        resolve(session.getIdToken().getJwtToken());
      });
    });
  }, [playerSession]);

  const changePassword = useCallback(async (oldPassword: string, newPassword: string): Promise<void> => {
    const pool = userPoolRef.current;
    if (!pool) throw new Error('Auth not initialized');
    const cognitoUser = pool.getCurrentUser();
    if (!cognitoUser) {
      throw new Error('No authenticated user');
    }

    return new Promise<void>((resolve, reject) => {
      cognitoUser.getSession((sessionErr: Error | null, session: CognitoUserSession | null) => {
        if (sessionErr || !session || !session.isValid()) {
          reject(sessionErr ?? new Error('Session is invalid'));
          return;
        }

        cognitoUser.changePassword(oldPassword, newPassword, (err?: Error) => {
          if (err) {
            reject(err);
            return;
          }
          resolve();
        });
      });
    });
  }, []);

  const sessionKind: SessionKind = user ? 'admin' : (playerSession ? 'player' : null);
  // A player session presents a synthetic user so existing UI (top bar) works.
  const effectiveUser: AuthUser | null = user
    ?? (playerSession ? { email: playerSession.team.name, sub: playerSession.team.team_id } : null);

  const value: AuthContextValue = {
    user: effectiveUser,
    sessionKind,
    team: playerSession?.team ?? null,
    isAuthenticated: user !== null || playerSession !== null,
    isLoading,
    signOut,
    getAccessToken,
    loginWithTeamCode,
    changePassword,
  };

  // Register the auth token getter with the graphqlClient module so it can access JWT tokens.
  // This bridges the React context to the non-React graphqlClient module.
  useEffect(() => {
    setAuthTokenGetter(getAccessToken);
    return () => {
      setAuthTokenGetter(null);
    };
  }, [getAccessToken]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
}

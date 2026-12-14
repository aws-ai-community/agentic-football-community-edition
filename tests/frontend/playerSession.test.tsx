/**
 * Live-fix coverage: team-code player session + admin "My Team" guidance.
 *  - TeamPageContainer shows admin guidance for an admin session (was blank).
 *  - TeamPageContainer shows a clear message when a player session has no team.
 *  - NavigationPanel shows role-appropriate items (player vs admin).
 * Run: npx vitest run tests/frontend/playerSession.test.tsx
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

// Mock the auth context so we can drive sessionKind without real Cognito.
const authState: any = { sessionKind: 'player', getAccessToken: vi.fn(async () => 'tok') };
vi.mock('../../frontend/src/contexts/AuthProvider', () => ({
  useAuth: () => authState,
}));

// Spy on router navigation while keeping the rest of react-router intact.
const navigateSpy = vi.fn();
vi.mock('react-router', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router')>();
  return { ...actual, useNavigate: () => navigateSpy };
});

// Mock the API client so no network happens.
const listMyTeams = vi.fn(async () => ({ items: [] as any[] }));
vi.mock('../../frontend/src/services/afApi', () => ({
  afApi: {
    listMyTeams: (...a: any[]) => listMyTeams(...a),
    getTeam: vi.fn(), editTeam: vi.fn(), setAgentSlot: vi.fn(), fitnessTest: vi.fn(),
  },
}));

const { TeamPageContainer } = await import('../../frontend/src/components/TeamPageContainer');
const NavigationPanel = (await import('../../frontend/src/components/NavigationPanel')).default;

beforeEach(() => {
  listMyTeams.mockClear();
  navigateSpy.mockClear();
  authState.sessionKind = 'player';
});

describe('TeamPageContainer guidance (live fix)', () => {
  it('admin session shows tournament-admin guidance, not a blank page, and does NOT query teams', async () => {
    authState.sessionKind = 'admin';
    render(<MemoryRouter><TeamPageContainer /></MemoryRouter>);
    await waitFor(() => expect(screen.getByText(/Admins run tournaments/i)).toBeInTheDocument());
    expect(listMyTeams).not.toHaveBeenCalled();   // admins have no playable team
  });

  it('player session with no team shows a clear message (not blank)', async () => {
    authState.sessionKind = 'player';
    listMyTeams.mockResolvedValueOnce({ items: [] });
    render(<MemoryRouter><TeamPageContainer /></MemoryRouter>);
    await waitFor(() => expect(screen.getByText(/No team found for this session/i)).toBeInTheDocument());
    expect(listMyTeams).toHaveBeenCalled();
  });
});

describe('NavigationPanel role items (live fix)', () => {
  it('player sees My Team / Play / History, not Admin', () => {
    authState.sessionKind = 'player';
    render(<MemoryRouter><NavigationPanel /></MemoryRouter>);
    expect(screen.getByText('My Team')).toBeInTheDocument();
    expect(screen.getByText('Play a match')).toBeInTheDocument();
    expect(screen.queryByText('Admin')).not.toBeInTheDocument();
  });

  it('admin sees Admin, not the player play items', () => {
    authState.sessionKind = 'admin';
    render(<MemoryRouter><NavigationPanel /></MemoryRouter>);
    expect(screen.getByText('Admin')).toBeInTheDocument();
    expect(screen.queryByText('Play a match')).not.toBeInTheDocument();
  });

  it('clicking an internal link navigates client-side (no full reload that drops the session)', () => {
    authState.sessionKind = 'player';
    render(<MemoryRouter><NavigationPanel /></MemoryRouter>);
    const link = screen.getByText('Play a match').closest('a')!;
    // The anchor carries the SPA href; the click must be intercepted (default
    // prevented) and routed through the router instead of reloading the page.
    const evt = new MouseEvent('click', { bubbles: true, cancelable: true });
    link.dispatchEvent(evt);
    expect(navigateSpy).toHaveBeenCalledWith('/play');
    expect(evt.defaultPrevented).toBe(true);
  });

  it('external community links are NOT intercepted (open normally)', () => {
    authState.sessionKind = 'player';
    render(<MemoryRouter><NavigationPanel /></MemoryRouter>);
    const link = screen.getByText('Community Discord').closest('a')!;
    fireEvent.click(link);
    expect(navigateSpy).not.toHaveBeenCalled();
  });
});

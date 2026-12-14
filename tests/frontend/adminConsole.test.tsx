/**
 * Task 10A.4 (+ live fix) — admin console: list existing tournaments on load,
 * create a tournament, select one, mint/list team codes, public link. Plus the
 * admin-gate helper. Run: npx vitest run tests/frontend/adminConsole.test.tsx
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { AdminConsole, TOURNAMENT_STATES, type AdminConsoleApi } from '../../frontend/src/components/AdminConsole';
import { isAdminToken, groupsFromToken } from '../../frontend/src/services/adminAuth';

function makeApi(over: Partial<AdminConsoleApi> = {}): AdminConsoleApi {
  const tournaments: any[] = [];
  const codes: any[] = [];
  return {
    listTournaments: vi.fn(async () => tournaments.slice()),
    createTournament: vi.fn(async (name: string) => {
      const t = { tournament_id: 'tour-123456789', status: 'registration', event_code: 'ABCD2345', name };
      tournaments.unshift({ tournament_id: t.tournament_id, name, status: t.status, event_code: t.event_code });
      return t;
    }),
    setStatus: vi.fn(async (_id: string, status: string) => ({ status })),
    publicLink: vi.fn(async () => ({ slug: 'slug1', url: '/e/slug1/' })),
    mintTeamCode: vi.fn(async (_id: string, name?: string) => {
      const c = { team_id: `t${codes.length}`, team_code: 'A'.repeat(32), name: name || 'New Team' };
      codes.push(c); return c;
    }),
    mintTeamCodesBulk: vi.fn(async (_id: string, count: number) => {
      const made = [];
      for (let i = 0; i < count; i++) {
        const c = { team_id: `t${codes.length}`, team_code: 'B'.repeat(32), name: `Atlas Team ${codes.length}` };
        codes.push(c); made.push(c);
      }
      return made;
    }),
    listTeamCodes: vi.fn(async () => codes.slice()),
    ...over,
  };
}

describe('admin gate helper (Req 9.1.5 UX)', () => {
  const payload = (groups: string[]) => {
    const b = (o: any) => Buffer.from(JSON.stringify(o)).toString('base64url');
    return `x.${b({ sub: 's', 'cognito:groups': groups })}.y`;
  };
  it('detects admin from the token groups', () => {
    expect(isAdminToken(payload(['admin']))).toBe(true);
    expect(isAdminToken(payload(['players']))).toBe(false);
    expect(groupsFromToken(payload(['admin', 'x']))).toEqual(['admin', 'x']);
  });
  it('handles a malformed token', () => {
    expect(isAdminToken('garbage')).toBe(false);
  });
  it('returns false for a team-code (non-JWT) token', () => {
    // 2-part base64url session token, not a JWT — must not crash or grant admin.
    expect(isAdminToken('abc.def')).toBe(false);
  });
});

describe('AdminConsole (Req 9.1.1/9.1.2/9.1.3)', () => {
  it('loads existing tournaments on mount and offers them to manage', async () => {
    const api = makeApi({
      listTournaments: vi.fn(async () => [
        { tournament_id: 't1', name: 'Existing Cup', status: 'registration', event_code: 'EXIS1234', public_slug: null },
      ]),
    });
    render(<AdminConsole api={api} />);
    await waitFor(() => expect(api.listTournaments).toHaveBeenCalled());
    // A1: existing tournaments are listed in a TABLE (name + event code), not a dropdown.
    await waitFor(() => {
      expect(screen.getByText('Existing Cup')).toBeInTheDocument();
      expect(screen.getByText('EXIS1234')).toBeInTheDocument();
    });
  });

  it('selecting a tournament row loads its team-codes panel (A1 table)', async () => {
    const api = makeApi({
      listTournaments: vi.fn(async () => [
        { tournament_id: 't1', name: 'Existing Cup', status: 'registration', event_code: 'EXIS1234', public_slug: null },
      ]),
    });
    const { container } = render(<AdminConsole api={api} />);
    await waitFor(() => expect(screen.getByText('Existing Cup')).toBeInTheDocument());
    // Single-selection table: click the row's selection control.
    const selector = container.querySelector('input[type="radio"], input[type="checkbox"]') as HTMLInputElement;
    expect(selector).toBeTruthy();
    fireEvent.click(selector);
    await waitFor(() => expect(screen.getByText('Team codes')).toBeInTheDocument());
    expect(api.listTeamCodes).toHaveBeenCalledWith('t1');
  });

  it('creates a tournament, refreshes the list, and shows it selected with its event code', async () => {
    const api = makeApi();
    render(<AdminConsole api={api} />);
    await waitFor(() => expect(api.listTournaments).toHaveBeenCalled());
    fireEvent.change(screen.getByPlaceholderText('e.g. AFC August'), { target: { value: 'AFC August' } });
    fireEvent.click(screen.getByText('Create'));
    await waitFor(() => expect(screen.getByText(/event code: ABCD2345/)).toBeInTheDocument());
    expect(api.createTournament).toHaveBeenCalledWith('AFC August');
    // Team codes panel appears once a tournament is selected.
    await waitFor(() => expect(screen.getByText('Team codes')).toBeInTheDocument());
  });

  it('mints + lists team codes for the selected tournament', async () => {
    const api = makeApi();
    render(<AdminConsole api={api} />);
    await waitFor(() => expect(api.listTournaments).toHaveBeenCalled());
    fireEvent.change(screen.getByPlaceholderText('e.g. AFC August'), { target: { value: 'Cup' } });
    fireEvent.click(screen.getByText('Create'));
    await waitFor(() => screen.getByText('Team codes'));
    fireEvent.change(screen.getByPlaceholderText('team name (optional)'), { target: { value: 'Fury Rovers' } });
    fireEvent.click(screen.getByText('Mint code'));
    await waitFor(() => expect(screen.getByText('Fury Rovers')).toBeInTheDocument());
    expect(api.mintTeamCode).toHaveBeenCalledWith('tour-123456789', 'Fury Rovers');
  });

  it('bulk-mints several team codes at once (A2)', async () => {
    const api = makeApi();
    render(<AdminConsole api={api} />);
    await waitFor(() => expect(api.listTournaments).toHaveBeenCalled());
    fireEvent.change(screen.getByPlaceholderText('e.g. AFC August'), { target: { value: 'Cup' } });
    fireEvent.click(screen.getByText('Create'));
    await waitFor(() => screen.getByText('Mint team codes'));
    fireEvent.click(screen.getByText('Mint team codes'));
    await waitFor(() => expect(api.mintTeamCodesBulk).toHaveBeenCalled());
    // default count is 8
    expect((api.mintTeamCodesBulk as any).mock.calls[0][1]).toBe(8);
    await waitFor(() => expect(screen.getByText('Atlas Team 0')).toBeInTheDocument());
  });

  it('shows the public leaderboard link for the selected tournament', async () => {
    const api = makeApi();
    render(<AdminConsole api={api} />);
    await waitFor(() => expect(api.listTournaments).toHaveBeenCalled());
    fireEvent.change(screen.getByPlaceholderText('e.g. AFC August'), { target: { value: 'Cup' } });
    fireEvent.click(screen.getByText('Create'));
    await waitFor(() => screen.getByText('Public leaderboard link'));
    fireEvent.click(screen.getByText('Public leaderboard link'));
    await waitFor(() => expect(screen.getByText(/\/e\/slug1\//)).toBeInTheDocument());
  });

  it('enumerates the lifecycle states', () => {
    expect(TOURNAMENT_STATES).toEqual(['draft', 'registration', 'in_progress', 'completed', 'archived']);
  });
});

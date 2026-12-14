/**
 * Task 10A.3 — match history + standings/leaderboard. Run: npx vitest run tests/frontend
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { HistoryStandingsPage, type HistoryStandingsApi } from '../../frontend/src/components/HistoryStandingsPage';

const MATCHES = [
  { match_id: 'm1', status: 'completed', home_team_name: 'My FC', away_team_name: 'Strands Attackers',
    result: { home_score: 2, away_score: 1 }, winner: 'home', is_practice: true, created_at: '2026-01-02' },
  { match_id: 'm2', status: 'failed', home_team_name: 'My FC', away_team_name: 'Strands Defenders',
    is_practice: true, created_at: '2026-01-01' },
];
const STANDINGS = [
  { rank: 1, team_id: 'a', team_name: 'Fury Dingoes', matches_played: 2, wins: 2, draws: 0, losses: 0, goals_scored: 8, goals_conceded: 3, goal_difference: 5, points: 6 },
  { rank: 2, team_id: 'b', team_name: 'My FC', matches_played: 2, wins: 1, draws: 0, losses: 1, goals_scored: 3, goals_conceded: 2, goal_difference: 1, points: 3 },
];

function makeApi(over: Partial<HistoryStandingsApi> = {}): HistoryStandingsApi {
  return {
    listMatches: vi.fn(async () => MATCHES as any),
    standings: vi.fn(async () => STANDINGS as any),
    ...over,
  };
}

describe('match history (Req 6.6)', () => {
  it('lists past matches with score + status', async () => {
    render(<HistoryStandingsPage api={makeApi()} />);
    await waitFor(() => expect(screen.getByText('My FC vs Strands Attackers')).toBeInTheDocument());
    expect(screen.getByText('2 : 1')).toBeInTheDocument();
    expect(screen.getByText('completed')).toBeInTheDocument();
    expect(screen.getByText('failed')).toBeInTheDocument();
  });

  it('shows an empty state with no matches', async () => {
    render(<HistoryStandingsPage api={makeApi({ listMatches: vi.fn(async () => []) })} />);
    await waitFor(() => expect(screen.getByText(/No matches yet/)).toBeInTheDocument());
  });
});

describe('standings (Req 9.3)', () => {
  it('loads + ranks a leaderboard on demand', async () => {
    const api = makeApi();
    render(<HistoryStandingsPage api={api} />);
    await waitFor(() => screen.getByText(/Match history/));
    fireEvent.change(screen.getByPlaceholderText('tournament id'), { target: { value: 'tour-1' } });
    fireEvent.click(screen.getByText('Load leaderboard'));
    await waitFor(() => expect(screen.getByText('Fury Dingoes')).toBeInTheDocument());
    expect(api.standings).toHaveBeenCalledWith('tour-1');
    expect(screen.getByText('+5')).toBeInTheDocument();     // GD formatting
  });

  it('auto-loads when a default tournament id is provided', async () => {
    const api = makeApi();
    render(<HistoryStandingsPage api={api} defaultTournamentId="tour-x" />);
    await waitFor(() => expect(api.standings).toHaveBeenCalledWith('tour-x'));
  });

  it('hides the manual tournament-id input for players (P8)', async () => {
    const api = makeApi();
    render(<HistoryStandingsPage api={api} defaultTournamentId="tour-x" hideTournamentInput />);
    await waitFor(() => expect(api.standings).toHaveBeenCalledWith('tour-x'));
    // No manual entry affordance when the player's leaderboard is auto-shown.
    expect(screen.queryByPlaceholderText('tournament id')).not.toBeInTheDocument();
    expect(screen.queryByText('Load leaderboard')).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByText('Fury Dingoes')).toBeInTheDocument());
  });
});

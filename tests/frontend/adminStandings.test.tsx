/**
 * A4 — admin standings manager: pick a tournament, void/correct a result.
 * Run: npx vitest run tests/frontend/adminStandings.test.tsx
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { AdminStandingsManager, type AdminStandingsApi } from '../../frontend/src/components/AdminStandingsManager';

const TOURNAMENTS = [{ tournament_id: 't1', name: 'Cup', status: 'in_progress', event_code: 'E1', public_slug: null }];
const MATCHES = [
  { match_id: 'm1', home_team_name: 'Aces', away_team_name: 'Bees', status: 'completed', result: { home_score: 2, away_score: 1 } },
];
const STANDINGS = [
  { rank: 1, team_id: 'A', team_name: 'Aces', matches_played: 1, wins: 1, draws: 0, losses: 0, goals_scored: 2, goals_conceded: 1, goal_difference: 1, points: 3 },
];

function makeApi(over: Partial<AdminStandingsApi> = {}): AdminStandingsApi {
  return {
    listTournaments: vi.fn(async () => TOURNAMENTS as any),
    standings: vi.fn(async () => STANDINGS as any),
    listMatches: vi.fn(async () => MATCHES as any),
    voidMatch: vi.fn(async () => []),
    correctMatch: vi.fn(async () => STANDINGS as any),
    ...over,
  };
}

async function pickTournament(container: HTMLElement) {
  // Single-selection table: click the row's selection control.
  await waitFor(() => expect(screen.getByText('Cup')).toBeInTheDocument());
  const selector = container.querySelector('input[type="radio"], input[type="checkbox"]') as HTMLInputElement;
  fireEvent.click(selector);
}

describe('AdminStandingsManager (A4)', () => {
  it('lists all tournaments and loads matches on pick', async () => {
    const api = makeApi();
    const { container } = render(<AdminStandingsManager api={api} />);
    await waitFor(() => expect(api.listTournaments).toHaveBeenCalled());
    await pickTournament(container);
    await waitFor(() => expect(screen.getByText('Aces vs Bees')).toBeInTheDocument());
    expect(api.listMatches).toHaveBeenCalledWith('t1');
  });

  it('voids a match and refreshes', async () => {
    const api = makeApi();
    const { container } = render(<AdminStandingsManager api={api} />);
    await waitFor(() => expect(api.listTournaments).toHaveBeenCalled());
    await pickTournament(container);
    await waitFor(() => screen.getByText('Aces vs Bees'));
    fireEvent.click(screen.getByText('Void'));
    await waitFor(() => expect(api.voidMatch).toHaveBeenCalledWith('m1'));
  });

  it('corrects a result via the modal', async () => {
    const api = makeApi();
    const { container } = render(<AdminStandingsManager api={api} />);
    await waitFor(() => expect(api.listTournaments).toHaveBeenCalled());
    await pickTournament(container);
    await waitFor(() => screen.getByText('Aces vs Bees'));
    fireEvent.click(screen.getByText('Correct'));
    await waitFor(() => expect(screen.getByText('Save result')).toBeInTheDocument());
    const home = screen.getByLabelText('home score');
    fireEvent.change(home, { target: { value: '5' } });
    fireEvent.click(screen.getByText('Save result'));
    await waitFor(() => expect(api.correctMatch).toHaveBeenCalledWith('m1', 5, 1));
  });
});

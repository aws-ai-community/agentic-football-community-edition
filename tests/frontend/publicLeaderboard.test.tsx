/**
 * Public leaderboard page (/e/:slug) — renders standings without login.
 * Run: npx vitest run tests/frontend/publicLeaderboard.test.tsx
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router';

const standingsBySlug = vi.fn();
vi.mock('../../frontend/src/services/afApi', () => ({
  afApi: { standingsBySlug: (...a: any[]) => standingsBySlug(...a) },
}));

const { PublicLeaderboard } = await import('../../frontend/src/components/PublicLeaderboard');

function renderAt(slug: string) {
  return render(
    <MemoryRouter initialEntries={[`/e/${slug}`]}>
      <Routes><Route path="/e/:slug" element={<PublicLeaderboard />} /></Routes>
    </MemoryRouter>,
  );
}

const row = (over: Partial<any> = {}) => ({
  rank: 1, team_id: 't1', team_name: 'Fury Rovers',
  matches_played: 3, wins: 2, draws: 1, losses: 0,
  goals_scored: 7, goals_conceded: 3, goal_difference: 4, points: 7, ...over,
});

beforeEach(() => standingsBySlug.mockReset());

describe('PublicLeaderboard (/e/:slug)', () => {
  it('loads standings by slug and shows the tournament name + rows', async () => {
    standingsBySlug.mockResolvedValueOnce({
      tournament_id: 'tid', name: 'AFC August', status: 'in_progress', items: [row(), row({ rank: 2, team_name: 'Iron FC', points: 3, goal_difference: -1 })],
    });
    renderAt('Xb3kXfGtFSTDn9QY');
    await waitFor(() => expect(standingsBySlug).toHaveBeenCalledWith('Xb3kXfGtFSTDn9QY'));
    await waitFor(() => expect(screen.getByText('AFC August')).toBeInTheDocument());
    expect(screen.getByText('Fury Rovers')).toBeInTheDocument();
    expect(screen.getByText('Iron FC')).toBeInTheDocument();
  });

  it('shows a friendly error when the slug is not found (404)', async () => {
    standingsBySlug.mockRejectedValueOnce(Object.assign(new Error('not found'), { status: 404 }));
    renderAt('nope');
    await waitFor(() => expect(screen.getByText(/No leaderboard found for this link/i)).toBeInTheDocument());
  });

  it('shows an empty state when there are no results yet', async () => {
    standingsBySlug.mockResolvedValueOnce({ tournament_id: 'tid', name: 'New Cup', status: 'registration', items: [] });
    renderAt('slug1');
    await waitFor(() => expect(screen.getByText('New Cup')).toBeInTheDocument());
    expect(screen.getByText(/No results yet/i)).toBeInTheDocument();
  });
});

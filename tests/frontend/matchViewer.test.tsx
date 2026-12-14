/**
 * Task 8.3 tests — live/replay match viewing: polls to in_progress then boots
 * the Unity viewer; replays a completed match; shows failure. UnityMatchViewer
 * is stubbed (no Unity loader in jsdom). Run: npx vitest run tests/frontend
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';

// Stub the Unity viewer so we don't try to load the WebGL build in tests.
vi.mock('../../frontend/src/components/UnityMatchViewer', () => ({
  UnityMatchViewer: ({ matchId, server }: { matchId: string; server: string }) => (
    <div data-testid="unity" data-match={matchId} data-server={server}>UNITY</div>
  ),
}));

const { MatchViewerPage } = await import('../../frontend/src/components/MatchViewerPage');

function hubUrlFor(matchId: string, mode: 'live' | 'replay') {
  return `wss://hub.example/${mode}/${matchId}`;
}

describe('MatchViewerPage (Task 8.3)', () => {
  it('boots the live viewer once the session is in_progress', async () => {
    const states = [
      { status: 'starting', match_id: 'm-1' },
      { status: 'in_progress', match_id: 'm-1' },
    ];
    let i = 0;
    const pollSession = vi.fn(async () => states[Math.min(i++, states.length - 1)] as any);

    render(<MatchViewerPage sessionId="s-1" pollSession={pollSession} hubUrlFor={hubUrlFor} pollIntervalMs={5} />);

    await waitFor(() => expect(screen.getByTestId('unity')).toBeInTheDocument());
    const el = screen.getByTestId('unity');
    expect(el.getAttribute('data-match')).toBe('m-1');
    expect(el.getAttribute('data-server')).toBe('wss://hub.example/live/m-1');
  });

  it('boots the live viewer while still `starting` (lazy-start: no deadlock)', async () => {
    // In the live model the hub starts the sim only when Unity JOINS, so the
    // session stays `starting` until the viewer connects. The page must boot the
    // viewer on `starting` — waiting for `in_progress` would deadlock.
    const pollSession = vi.fn(async () => ({ status: 'starting', match_id: 'm-live' } as any));

    render(<MatchViewerPage sessionId="s-live" pollSession={pollSession} hubUrlFor={hubUrlFor} pollIntervalMs={5} />);

    await waitFor(() => expect(screen.getByTestId('unity')).toBeInTheDocument());
    expect(screen.getByTestId('unity').getAttribute('data-server')).toBe('wss://hub.example/live/m-live');
  });

  it('boots the replay viewer for a completed match', async () => {
    const pollSession = vi.fn(async () => ({
      status: 'completed', match_id: 'm-2', result: { home_score: 2, away_score: 1 },
    } as any));

    render(<MatchViewerPage sessionId="s-2" pollSession={pollSession} hubUrlFor={hubUrlFor} pollIntervalMs={5} />);

    await waitFor(() => expect(screen.getByTestId('unity')).toBeInTheDocument());
    expect(screen.getByTestId('unity').getAttribute('data-server')).toBe('wss://hub.example/replay/m-2');
    // score shown
    await waitFor(() => expect(screen.getByText(/2 : 1/)).toBeInTheDocument());
  });

  it('shows a failure diagnostic and no viewer', async () => {
    const pollSession = vi.fn(async () => ({
      status: 'failed', match_id: 'm-3', error: 'agent runtime unreachable',
    } as any));

    render(<MatchViewerPage sessionId="s-3" pollSession={pollSession} hubUrlFor={hubUrlFor} pollIntervalMs={5} />);

    await waitFor(() => expect(screen.getByText(/could not be completed/i)).toBeInTheDocument());
    expect(screen.getByText(/agent runtime unreachable/)).toBeInTheDocument();
    expect(screen.queryByTestId('unity')).toBeNull();
  });
});

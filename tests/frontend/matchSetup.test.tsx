/**
 * Task 10A.2 — match setup (bot pick + start), live view transition, coach chat.
 * MatchViewerPage is stubbed (no Unity in jsdom). Run: npx vitest run tests/frontend
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';

vi.mock('../../frontend/src/components/MatchViewerPage', () => ({
  MatchViewerPage: ({ sessionId }: { sessionId: string }) => (
    <div data-testid="viewer" data-session={sessionId}>VIEWER</div>
  ),
}));

const { MatchSetupPage, BOT_OPTIONS } = await import('../../frontend/src/components/MatchSetupPage');
const { CoachChatPanel } = await import('../../frontend/src/components/CoachChatPanel');

function makeApi(over: any = {}) {
  return {
    start: vi.fn(async (_bot: string) => ({ match_id: 'm-1', session_id: 's-1' })),
    pollSession: vi.fn(async () => ({ status: 'in_progress', match_id: 'm-1' })),
    hubUrlFor: async (mid: string) => `wss://hub/${mid}`,
    postCoachChat: vi.fn(async () => {}),
    summary: {
      listModels: vi.fn(async () => ({ default: 'd', premium: [], cost_note: '' })),
      getSummary: vi.fn(async () => ({ overview: '', goal_sentences: [], coaching_tip: '', cached: false, language: 'en' })),
    },
    ...over,
  };
}

describe('MatchSetupPage (Req 6.1.1)', () => {
  it('offers the three bundled bots', () => {
    render(<MatchSetupPage api={makeApi()} />);
    // Assert against the current BOT_OPTIONS labels so copy edits don't break
    // this test — the contract is "the three bot keys, each shown by its label".
    expect(BOT_OPTIONS.map((b) => b.key)).toEqual(['balanced', 'aggressive', 'defensive']);
    for (const bot of BOT_OPTIONS) {
      expect(screen.getByText(bot.label)).toBeInTheDocument();
    }
  });

  it('starts a match and transitions to the live viewer', async () => {
    const api = makeApi();
    render(<MatchSetupPage api={api} />);
    fireEvent.click(screen.getByText('Kick off'));
    await waitFor(() => expect(screen.getByTestId('viewer')).toBeInTheDocument());
    expect(api.start).toHaveBeenCalledWith('balanced');
    expect(screen.getByTestId('viewer').getAttribute('data-session')).toBe('s-1');
  });

  it('shows a diagnostic if start fails', async () => {
    const api = makeApi({ start: vi.fn(async () => { throw new Error('team not playable'); }) });
    render(<MatchSetupPage api={api} />);
    fireEvent.click(screen.getByText('Kick off'));
    await waitFor(() => expect(screen.getByText(/team not playable/)).toBeInTheDocument());
    expect(screen.queryByTestId('viewer')).toBeNull();
  });

  it('coach chat posts to the running match', async () => {
    const api = makeApi();
    render(<MatchSetupPage api={api} />);
    fireEvent.click(screen.getByText('Kick off'));
    await waitFor(() => screen.getByTestId('viewer'));
    const input = screen.getByPlaceholderText(/press higher/);
    fireEvent.change(input, { target: { value: 'sit deeper' } });
    fireEvent.click(screen.getByText('Send'));
    await waitFor(() => expect(api.postCoachChat).toHaveBeenCalledWith('m-1', 'sit deeper'));
    await waitFor(() => expect(screen.getByText(/sit deeper/)).toBeInTheDocument());
  });
});

describe('CoachChatPanel (Req 8.3)', () => {
  it('sends non-empty text and echoes it', async () => {
    const onSend = vi.fn(async () => {});
    render(<CoachChatPanel onSend={onSend} />);
    const input = screen.getByPlaceholderText(/press higher/);
    fireEvent.change(input, { target: { value: 'shoot on sight' } });
    fireEvent.click(screen.getByText('Send'));
    await waitFor(() => expect(onSend).toHaveBeenCalledWith('shoot on sight'));
  });

  it('does not send empty text', async () => {
    const onSend = vi.fn(async () => {});
    render(<CoachChatPanel onSend={onSend} />);
    fireEvent.click(screen.getByText('Send'));
    expect(onSend).not.toHaveBeenCalled();
  });
});

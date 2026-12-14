/**
 * Task 10A.5 — match summary panel: pick a narration model (with a premium cost
 * warning) and generate an AI summary (overview + goals + coaching tip).
 * Run: npx vitest run tests/frontend/summaryPanel.test.tsx
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { SummaryPanel, type SummaryPanelApi } from '../../frontend/src/components/SummaryPanel';

const MODELS = {
  default: 'us.amazon.nova-micro-v1:0',
  premium: ['us.amazon.nova-pro-v1:0'],
  cost_note: 'Default is low-cost. Premium models cost more per match.',
};

function makeApi(over: Partial<SummaryPanelApi> = {}): SummaryPanelApi {
  return {
    listModels: vi.fn(async () => MODELS),
    getSummary: vi.fn(async (_matchId: string, model?: string) => ({
      overview: `Overview via ${model || MODELS.default}.`,
      goal_sentences: ['Home scored at 42s.'],
      coaching_tip: 'Press higher up the pitch.',
      cached: false,
      language: 'en',
    })),
    ...over,
  };
}

describe('SummaryPanel (Req 6.1.4 / 8.4)', () => {
  it('generates a summary with the default model (no cost warning)', async () => {
    const api = makeApi();
    render(<SummaryPanel matchId="m1" api={api} />);
    await waitFor(() => expect(api.listModels).toHaveBeenCalled());
    expect(screen.queryByText('Premium model selected')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('Generate summary'));
    await waitFor(() => expect(screen.getByText(/Overview via us.amazon.nova-micro/)).toBeInTheDocument());
    expect(api.getSummary).toHaveBeenCalledWith('m1', MODELS.default);
    expect(screen.getByText('Press higher up the pitch.')).toBeInTheDocument();
  });

  it('surfaces backend errors', async () => {
    const api = makeApi({ getSummary: vi.fn(async () => { throw new Error('bedrock unavailable'); }) });
    render(<SummaryPanel matchId="m1" api={api} />);
    await waitFor(() => expect(api.listModels).toHaveBeenCalled());
    fireEvent.click(screen.getByText('Generate summary'));
    await waitFor(() => expect(screen.getByText(/bedrock unavailable/)).toBeInTheDocument());
  });
});

/**
 * Task 10A.5 — premium-model selector must warn about cost when a non-default
 * (premium) model is picked (Req 6.1.4 / 8.4). The selector is pure + injected.
 * Run: npx vitest run tests/frontend/modelSelector.test.tsx
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import {
  ModelSelector,
  isPremiumSelection,
  type ModelSelectorApi,
} from '../../frontend/src/components/ModelSelector';

const MODELS = {
  default: 'us.amazon.nova-micro-v1:0',
  premium: ['us.amazon.nova-pro-v1:0', 'anthropic.claude-3-5-sonnet-20241022-v2:0'],
  cost_note: 'Default is low-cost. Premium models cost more per match.',
};

function makeApi(over: Partial<ModelSelectorApi> = {}): ModelSelectorApi {
  return {
    listModels: vi.fn(async () => MODELS),
    ...over,
  };
}

describe('isPremiumSelection', () => {
  it('flags any model that is not the default', () => {
    expect(isPremiumSelection(MODELS.default, MODELS)).toBe(false);
    expect(isPremiumSelection('us.amazon.nova-pro-v1:0', MODELS)).toBe(true);
    // a listed premium always counts even if it somehow equalled default-ish
    expect(isPremiumSelection('anthropic.claude-3-5-sonnet-20241022-v2:0', MODELS)).toBe(true);
  });
});

describe('ModelSelector (Req 6.1.4 / 8.4)', () => {
  it('loads models and defaults to the low-cost model with no cost-warning alert', async () => {
    const api = makeApi();
    const onChange = vi.fn();
    render(<ModelSelector api={api} value={MODELS.default} onChange={onChange} />);
    await waitFor(() => expect(api.listModels).toHaveBeenCalled());
    // the gated warning alert is absent for the default model
    expect(screen.queryByText('Premium model selected')).not.toBeInTheDocument();
  });

  it('shows a cost-warning alert when a premium model is the current value', async () => {
    const api = makeApi();
    render(<ModelSelector api={api} value={'us.amazon.nova-pro-v1:0'} onChange={vi.fn()} />);
    await waitFor(() => expect(screen.getByText('Premium model selected')).toBeInTheDocument());
    expect(screen.getByText(/will cost more per match/i)).toBeInTheDocument();
  });

  it('is a controlled selector — warning toggles with the value prop', async () => {
    const api = makeApi();
    const onChange = vi.fn();
    const { rerender } = render(
      <ModelSelector api={api} value={MODELS.default} onChange={onChange} />,
    );
    await waitFor(() => expect(api.listModels).toHaveBeenCalled());
    // default: no warning; the trigger shows the current value
    expect(screen.queryByText('Premium model selected')).not.toBeInTheDocument();
    expect(screen.getByRole('button')).toHaveTextContent(MODELS.default);

    // switching the controlled value to a premium model surfaces the warning
    rerender(<ModelSelector api={api} value={'us.amazon.nova-pro-v1:0'} onChange={onChange} />);
    await waitFor(() => expect(screen.getByText('Premium model selected')).toBeInTheDocument());
    expect(screen.getByRole('button')).toHaveTextContent('us.amazon.nova-pro-v1:0');
  });
});

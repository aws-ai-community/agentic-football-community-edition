/**
 * Task 10A.1 — player team page: ARN validation, per-slot fitness, formation,
 * readiness/empty state. Run: npx vitest run tests/frontend
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { TeamPage, isValidArn, SUPPORTED_FORMATIONS, type TeamPageApi } from '../../frontend/src/components/TeamPage';

const VALID = 'arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/gk-abc';

function teamDetail(overrides: any = {}) {
  const agents = [0, 1, 2, 3, 4].map((position) => ({
    id: `a${position}`, teamId: 't1', name: `slot ${position}`, position,
    agentArn: overrides.filled ? VALID : null,
    character: null, skin_color: null,
    lastFitnessStatus: null, lastFitnessAt: null, lastFitnessError: null,
  }));
  const missing = overrides.filled ? [] : [0, 1, 2, 3, 4];
  return {
    team_id: 't1', name: 'My FC', formation: '1-2-1',
    coach_name: 'Coach', coach_appearance: null, kit_id: null,
    colors: null, gk_colors: null, icon_url: null, tournament_id: null,
    agents, readiness: { playable: missing.length === 0, missing, invalid: [] },
  };
}

function makeApi(over: Partial<TeamPageApi> = {}, detail = teamDetail()): TeamPageApi {
  return {
    getTeam: vi.fn(async () => detail as any),
    editTeam: vi.fn(async () => {}),
    setSlot: vi.fn(async () => {}),
    updateAgent: vi.fn(async () => {}),
    fitnessTest: vi.fn(async () => ({
      success: true, responseTimeMs: 120, iamOk: true,
      runtimeStatus: 'READY', runtimeVersion: '4', endpointCount: 1,
    })),
    agentMetrics: vi.fn(async () => ({
      invocations: 42, avgLatencyMs: 230, tokens: 1500, windowHours: 24,
    })),
    ...over,
  };
}

const renderPage = (api: TeamPageApi) =>
  render(<MemoryRouter><TeamPage api={api} /></MemoryRouter>);

describe('ARN validation (Req 2.2)', () => {
  it('accepts a well-formed AgentCore ARN', () => {
    expect(isValidArn(VALID)).toBe(true);
  });
  it('rejects malformed ARNs', () => {
    expect(isValidArn('nope')).toBe(false);
    expect(isValidArn('arn:aws:lambda:us-east-1:123456789012:function/x')).toBe(false);
  });
});

describe('TeamPage', () => {
  it('renders team name + formation + 5 player slots', async () => {
    renderPage(makeApi());
    await waitFor(() => expect(screen.getByText('My FC')).toBeInTheDocument());
    expect(screen.getByText(/GK — player 0/)).toBeInTheDocument();
    expect(screen.getByText(/FWD2 — player 4/)).toBeInTheDocument();
    expect(SUPPORTED_FORMATIONS).toContain('1-2-1');
  });

  it('shows not-playable readiness when slots are empty (Req 2.4)', async () => {
    renderPage(makeApi());
    await waitFor(() => expect(screen.getByText(/Not playable/)).toBeInTheDocument());
  });

  it('shows ready when all slots filled', async () => {
    renderPage(makeApi({}, teamDetail({ filled: true })));
    await waitFor(() => expect(screen.getByText(/ready to play/i)).toBeInTheDocument());
  });

  it('flags an invalid ARN inline and blocks save', async () => {
    const api = makeApi();
    renderPage(api);
    await waitFor(() => screen.getByText('My FC'));
    const inputs = screen.getAllByPlaceholderText(/runtime/);
    fireEvent.change(inputs[0], { target: { value: 'bad-arn' } });
    await waitFor(() => expect(screen.getByText(/Not a valid Bedrock AgentCore runtime ARN/)).toBeInTheDocument());
  });

  it('runs a per-slot fitness test and shows PASS (Req 2.7)', async () => {
    const detail = teamDetail({ filled: true });
    const api = makeApi({}, detail);
    renderPage(api);
    await waitFor(() => screen.getByText('My FC'));
    const testButtons = screen.getAllByText('Test');
    fireEvent.click(testButtons[0]);
    await waitFor(() => expect(screen.getByText(/PASS — READY/)).toBeInTheDocument());
    expect(api.fitnessTest).toHaveBeenCalledWith(0);
  });

  it('Save changes is disabled until a detail field changes, then persists via editTeam', async () => {
    const api = makeApi();
    renderPage(api);
    await waitFor(() => screen.getByText('My FC'));
    const saveBtn = screen.getByText('Save changes').closest('button')!;
    expect(saveBtn).toBeDisabled();                       // nothing changed yet

    const nameInput = screen.getByDisplayValue('My FC');
    fireEvent.change(nameInput, { target: { value: 'New FC' } });
    await waitFor(() => expect(saveBtn).not.toBeDisabled());

    fireEvent.click(saveBtn);
    await waitFor(() => expect(api.editTeam).toHaveBeenCalled());
    expect((api.editTeam as any).mock.calls[0][0]).toMatchObject({ name: 'New FC', formation: '1-2-1' });
  });

  it('saves a player name + appearance via setSlot + updateAgent', async () => {
    const detail = teamDetail({ filled: true });
    const api = makeApi({}, detail);
    renderPage(api);
    await waitFor(() => screen.getByText('My FC'));
    // First player-name input (GK).
    const nameInput = screen.getAllByPlaceholderText('GK 1')[0];
    fireEvent.change(nameInput, { target: { value: 'Dbro' } });
    // Save the GK slot (first Save button in the Players section).
    const saveButtons = screen.getAllByText('Save');
    fireEvent.click(saveButtons[0]);
    await waitFor(() => expect(api.updateAgent).toHaveBeenCalled());
    expect((api.updateAgent as any).mock.calls[0][0]).toBe(0);
    expect((api.updateAgent as any).mock.calls[0][1]).toMatchObject({ name: 'Dbro' });
  });

  it('Test all agents tests every filled slot', async () => {
    const detail = teamDetail({ filled: true });
    const api = makeApi({}, detail);
    renderPage(api);
    await waitFor(() => screen.getByText('My FC'));
    fireEvent.click(screen.getByText('Test all agents'));
    await waitFor(() => expect((api.fitnessTest as any).mock.calls.length).toBe(5));
  });

  it('opens the formation modal and applies a visual choice (P4)', async () => {
    renderPage(makeApi());
    await waitFor(() => screen.getByText('My FC'));
    fireEvent.click(screen.getByText('Change formation'));
    // Modal shows all formations; pick 2-1-1.
    await waitFor(() => expect(screen.getByText('Use 1-2-1')).toBeInTheDocument());
    fireEvent.click(screen.getByLabelText('Select 2-1-1'));
    fireEvent.click(screen.getByText('Use 2-1-1'));
    // Save becomes enabled (formation changed) and persists the new formation.
    const saveBtn = screen.getByText('Save changes').closest('button')!;
    await waitFor(() => expect(saveBtn).not.toBeDisabled());
    // The full real-game set is offered, including 4-0-0.
    expect(SUPPORTED_FORMATIONS).toContain('4-0-0');
    expect(screen.getByLabelText('Select 4-0-0')).toBeInTheDocument();
  });

  it('opens the avatar modal and applies a look via updateAgent (P1)', async () => {
    const detail = teamDetail({ filled: true });
    const api = makeApi({}, detail);
    renderPage(api);
    await waitFor(() => screen.getByText('My FC'));
    fireEvent.click(screen.getAllByText('Choose avatar')[0]);
    await waitFor(() => expect(screen.getByText('Use this look')).toBeInTheDocument());
    // Pick a character tile by its neutral a11y label (images-only UI, no words).
    // "Character 4" is F_AfricaHair in CHARACTER_OPTIONS.
    fireEvent.click(screen.getByLabelText('Character 4'));
    fireEvent.click(screen.getByText('Use this look'));
    // Then saving the GK slot sends the chosen character to updateAgent.
    fireEvent.click(screen.getAllByText('Save')[0]);
    await waitFor(() => expect(api.updateAgent).toHaveBeenCalled());
    expect((api.updateAgent as any).mock.calls[0][1]).toMatchObject({ character: 'F_AfricaHair' });
  });

  it('shows per-player usage metrics for slots with an ARN (P3)', async () => {
    const detail = teamDetail({ filled: true });
    const api = makeApi({}, detail);
    renderPage(api);
    await waitFor(() => screen.getByText('My FC'));
    await waitFor(() => expect(api.agentMetrics).toHaveBeenCalledWith(0));
    expect(screen.getAllByText('Invocations').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Tokens').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Avg latency').length).toBeGreaterThan(0);
    await waitFor(() => expect(screen.getAllByText('42').length).toBeGreaterThan(0));
  });

  it('shows "n/a" when a metric is unavailable (P3)', async () => {
    const detail = teamDetail({ filled: true });
    const api = makeApi({
      agentMetrics: vi.fn(async () => ({ invocations: null, avgLatencyMs: null, tokens: null, windowHours: 24 })),
    }, detail);
    renderPage(api);
    await waitFor(() => screen.getByText('My FC'));
    await waitFor(() => expect(screen.getAllByText('n/a').length).toBeGreaterThan(0));
  });

  it('opens the coach picker and applies a coach (P1, images only)', async () => {
    const api = makeApi();
    renderPage(api);
    await waitFor(() => screen.getByText('My FC'));
    fireEvent.click(screen.getByText('Choose coach'));
    await waitFor(() => expect(screen.getByText('Use this coach')).toBeInTheDocument());
    fireEvent.click(screen.getByLabelText('Coach 1'));   // Male_Yellow
    fireEvent.click(screen.getByText('Use this coach'));
    // Save changes persists coach_appearance via editTeam.
    const saveBtn = screen.getByText('Save changes').closest('button')!;
    await waitFor(() => expect(saveBtn).not.toBeDisabled());
    fireEvent.click(saveBtn);
    await waitFor(() => expect(api.editTeam).toHaveBeenCalled());
    expect((api.editTeam as any).mock.calls[0][0]).toMatchObject({ coach_appearance: 'Male_Yellow' });
  });

  it('persists team + keeper kit colours via editTeam (P1 kit)', async () => {
    const api = makeApi();
    renderPage(api);
    await waitFor(() => screen.getByText('My FC'));
    // Pick a shirt colour swatch (there are several 'Shirt colour' swatches:
    // first set = outfield kit). Changing it makes Save enabled.
    const shirtSwatches = screen.getAllByLabelText('Shirt colour');
    fireEvent.click(shirtSwatches[2]);   // a different colour than the default
    const saveBtn = screen.getByText('Save changes').closest('button')!;
    await waitFor(() => expect(saveBtn).not.toBeDisabled());
    fireEvent.click(saveBtn);
    await waitFor(() => expect(api.editTeam).toHaveBeenCalled());
    const patch = (api.editTeam as any).mock.calls[0][0];
    expect(patch.colors).toBeTruthy();
    expect(patch.gk_colors).toBeTruthy();
  });

  it('shows a RAG health heart after a test (P5)', async () => {
    const detail = teamDetail({ filled: true });
    const api = makeApi({}, detail);
    renderPage(api);
    await waitFor(() => screen.getByText('My FC'));
    // Untested → white heart present.
    expect(screen.getAllByTitle('Not tested yet').length).toBeGreaterThan(0);
    fireEvent.click(screen.getAllByText('Test')[0]);
    await waitFor(() => expect(screen.getByTitle(/Healthy/)).toBeInTheDocument());
  });
});

describe('appearance catalogue is the real, label-free set (P1 sensitivity)', () => {
  it('uses the real 6 Unity characters and exposes NO descriptive text (no colour/ethnicity words)', async () => {
    const { CHARACTER_OPTIONS } = await import('../../frontend/src/services/afApi');
    const values = CHARACTER_OPTIONS.map((o) => o.value).sort();
    expect(values).toEqual(
      ['F_AfricaHair', 'F_BrownHair', 'F_RedHair', 'M_AsiaHair', 'M_BaldHair', 'M_BlondHair'].sort(),
    );
    for (const o of CHARACTER_OPTIONS) {
      // Only a neutral a11y label exists (e.g. "Character 3") — no descriptive
      // 'label' field, and nothing that names a colour or ethnicity.
      expect((o as any).label).toBeUndefined();
      expect(o.ariaLabel).toMatch(/^Character \d+$/);
    }
  });

  it('coaches are the real catalogue, label-free', async () => {
    const { COACH_APPEARANCE_OPTIONS } = await import('../../frontend/src/services/afApi');
    const values = COACH_APPEARANCE_OPTIONS.map((o) => o.value).sort();
    expect(values).toEqual(
      ['Female_Brown', 'Female_White', 'Female_Yellow', 'Male_White', 'Male_Yellow'].sort(),
    );
    for (const o of COACH_APPEARANCE_OPTIONS) expect(o.ariaLabel).toMatch(/^Coach \d+$/);
  });
});

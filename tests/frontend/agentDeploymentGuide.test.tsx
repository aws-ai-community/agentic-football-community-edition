/**
 * Task 5.4 tests — the agent-deployment guide content is complete and the
 * empty-team state links to it (Req 2.6). Run: npx vitest run tests/frontend
 */
import { describe, it, expect } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

import {
  DEPLOY_STEPS, IO_CONTRACT_NOTES, COMMAND_SUMMARY,
  SAMPLE_COMMAND_REPLY, SAMPLE_TICK_INPUT, GUIDE_ROUTE, GUIDE_TITLE,
  SAMPLE_AGENTS_REPO_PATH,
} from '../../frontend/src/content/agentDeploymentGuide';
import { AgentDeploymentGuide } from '../../frontend/src/components/AgentDeploymentGuide';
import { EmptyTeamState } from '../../frontend/src/components/EmptyTeamState';

describe('guide content (Req 2.6)', () => {
  it('links to the bundled sample-agents deployment method', () => {
    expect(SAMPLE_AGENTS_REPO_PATH).toContain('agentic-football-sample-agents');
    const stepsText = DEPLOY_STEPS.map((s) => s.body).join(' ');
    expect(stepsText).toMatch(/agentcore/i);      // agentcore harness/CLI
    expect(stepsText).toMatch(/deploy_all\.py/);  // the sample deploy method
  });

  it('walks a new user from a sample to 5 pasted ARNs', () => {
    expect(DEPLOY_STEPS.length).toBeGreaterThanOrEqual(5);
    const all = DEPLOY_STEPS.map((s) => `${s.title} ${s.body}`).join(' ');
    expect(all).toMatch(/arn:aws:bedrock-agentcore/);   // ARN shape shown
    expect(all).toMatch(/slot/i);                        // paste into slots
    expect(all).toMatch(/fitness|test/i);                // fitness test step
  });

  it('documents the per-tick input/output contract', () => {
    expect(SAMPLE_TICK_INPUT).toMatch(/"myPlayers"/);
    expect(SAMPLE_TICK_INPUT).toMatch(/"gameState"/);
    // reply contract shape
    const reply = JSON.parse(SAMPLE_COMMAND_REPLY);
    expect(Array.isArray(reply)).toBe(true);
    for (const key of ['commandType', 'playerId', 'parameters', 'duration']) {
      expect(reply[0]).toHaveProperty(key);
    }
    const notes = IO_CONTRACT_NOTES.join(' ');
    expect(notes).toMatch(/tick/i);
    expect(notes).toMatch(/hold its last command/i);   // resilience contract
    // The canonical-pitch coordinate blurb was removed (implementation detail).
    expect(notes).not.toMatch(/canonical pitch/i);
    expect(notes).not.toMatch(/\[-7, 7\]/);
  });

  it('lists the full command set', () => {
    const types = COMMAND_SUMMARY.map((c) => c.commandType);
    for (const t of ['MOVE_TO', 'SHOOT', 'PASS', 'GK_DISTRIBUTE', 'PRESS_BALL',
      'MARK', 'INTERCEPT', 'SLIDE_TACKLE', 'SET_STANCE', 'CLEAR_OVERRIDE', 'RESET']) {
      expect(types).toContain(t);
    }
  });
});

describe('guide page renders', () => {
  it('shows the title, a deploy step, and the command table', () => {
    render(<MemoryRouter><AgentDeploymentGuide /></MemoryRouter>);
    expect(screen.getByText(GUIDE_TITLE)).toBeInTheDocument();
    expect(screen.getByText(DEPLOY_STEPS[0].title)).toBeInTheDocument();
    expect(screen.getAllByText('SHOOT').length).toBeGreaterThan(0);
  });

  it('links to the official AWS workshop', () => {
    render(<MemoryRouter><AgentDeploymentGuide /></MemoryRouter>);
    const links = screen.getAllByText(/AWS Agentic Football workshop/i);
    expect(links.length).toBeGreaterThan(0);
    const anchor = links[0].closest('a')!;
    expect(anchor).toHaveAttribute('href', 'https://catalog.workshops.aws/agentic-football/en-US');
  });

  it('offers both CLI and Harness deploy tabs (P9)', async () => {
    const { HARNESS_DEPLOY_STEPS } = await import('../../frontend/src/content/agentDeploymentGuide');
    render(<MemoryRouter><AgentDeploymentGuide /></MemoryRouter>);
    const cliTab = screen.getByText(/CLI \(local/);
    const harnessTab = screen.getByText(/Harness \(no local setup\)/);
    expect(cliTab).toBeInTheDocument();
    expect(harnessTab).toBeInTheDocument();
    // Switch to the Harness tab and see its first step.
    fireEvent.click(harnessTab);
    await waitFor(() => expect(screen.getByText(HARNESS_DEPLOY_STEPS[0].title)).toBeInTheDocument());
  });

  it('Harness steps describe the no-code AgentCore console flow, not the deploy script', async () => {
    const { HARNESS_DEPLOY_STEPS } = await import('../../frontend/src/content/agentDeploymentGuide');
    const all = HARNESS_DEPLOY_STEPS.map((s) => `${s.title} ${s.body}`).join(' ').toLowerCase();
    // Harness = clickops in the AgentCore console (model + instructions + tools).
    expect(all).toMatch(/agentcore/);
    expect(all).toMatch(/console/);
    expect(all).toMatch(/no-code|no code|config/);
    expect(all).toMatch(/instructions|prompt/);
    // It must NOT tell people to run the CLI deploy script (that's the CLI tab).
    expect(all).not.toContain('deploy-all');
    expect(all).not.toContain('agentcore deploy');
  });
});

describe('empty-team state links to the guide (Req 2.6)', () => {
  it('renders a button that navigates to the guide route', () => {
    render(<MemoryRouter><EmptyTeamState /></MemoryRouter>);
    expect(screen.getByText(GUIDE_TITLE)).toBeInTheDocument();
    expect(screen.getByText(/haven’t deployed any agents/i)).toBeInTheDocument();
    expect(GUIDE_ROUTE).toBe('/deploy-agents');
  });
});

/**
 * Task 10A.0 proof — the arcade-styled standings renders from OUR components +
 * tokens (no upstream code). Run: npx vitest run tests/frontend
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { ArcadeStandingsProof } from '../../frontend/src/components/ArcadeStandingsProof';
import { afColors, afFonts } from '../../frontend/src/theme/afTokens';

describe('arcade visual-identity proof (Task 10A.0)', () => {
  it('renders ranked standings in our own component', () => {
    render(<ArcadeStandingsProof />);
    expect(screen.getByText('LEAGUE STANDINGS')).toBeInTheDocument();
    expect(screen.getByText('Fury Dingoes')).toBeInTheDocument();
    expect(screen.getByText('My FC')).toBeInTheDocument();
    // table headers present (arcade columns)
    expect(screen.getByText('PTS')).toBeInTheDocument();
    expect(screen.getByText('TEAM')).toBeInTheDocument();
    // goal-difference formatting proves row data rendered
    expect(screen.getByText('+5')).toBeInTheDocument();
  });

  it('uses the extracted arcade tokens (palette + display font)', () => {
    expect(afColors.background).toBe('#0d0d0d');
    expect(afColors.heading).toBe('#00ffff');
    expect(afColors.accent).toBe('#00ff00');
    expect(afFonts.display).toMatch(/Press Start 2P/);
  });

  it('accepts injected rows (wired to OUR data, not upstream)', () => {
    render(<ArcadeStandingsProof rows={[
      { rank: 1, team_name: 'Only FC', matches_played: 1, wins: 1, draws: 0, losses: 0, goal_difference: 3, points: 3 },
    ]} />);
    expect(screen.getByText('Only FC')).toBeInTheDocument();
    expect(screen.getByText('+3')).toBeInTheDocument();
  });
});

import { afColors, afFonts, afType, afSpacing } from '../theme/afTokens';

/**
 * Task 10A.0 proof page — a standings view rebuilt in OUR OWN React using the
 * extracted arcade visual identity (afTokens), wired to injected data (no
 * upstream bundle/API/auth). Demonstrates that we can reproduce the look-and-feel
 * faithfully with code we own. Standings row shape matches our Section 10.2 API.
 */

export interface StandingRow {
  rank: number;
  team_name: string;
  matches_played: number;
  wins: number;
  draws: number;
  losses: number;
  goal_difference: number;
  points: number;
}

const DEMO_ROWS: StandingRow[] = [
  { rank: 1, team_name: 'Fury Dingoes', matches_played: 2, wins: 2, draws: 0, losses: 0, goal_difference: 5, points: 6 },
  { rank: 2, team_name: 'My FC', matches_played: 2, wins: 1, draws: 0, losses: 1, goal_difference: 1, points: 3 },
  { rank: 3, team_name: 'Strands Attackers', matches_played: 2, wins: 0, draws: 1, losses: 1, goal_difference: -2, points: 1 },
];

export function ArcadeStandingsProof({ rows = DEMO_ROWS }: { rows?: StandingRow[] }) {
  const th: React.CSSProperties = {
    fontFamily: afFonts.display, fontSize: afType.button.size,
    color: afColors.heading, textAlign: 'left', padding: '10px 12px',
    borderBottom: `2px solid ${afColors.accentBorder}`,
  };
  const td: React.CSSProperties = {
    fontFamily: afFonts.body, fontSize: afType.body.size,
    color: afColors.text, padding: '10px 12px',
    borderBottom: '1px solid #222',
  };

  return (
    <div style={{ background: afColors.background, color: afColors.text, minHeight: '100%', padding: 24 }}>
      <h1 style={{ fontFamily: afFonts.display, fontSize: afType.h1.size, color: afColors.heading, margin: '0 0 20px' }}>
        LEAGUE STANDINGS
      </h1>

      <table style={{ borderCollapse: 'collapse', width: '100%', maxWidth: 720 }} aria-label="League standings">
        <thead>
          <tr>
            {['#', 'TEAM', 'P', 'W', 'D', 'L', 'GD', 'PTS'].map((h) => (
              <th key={h} style={th}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.rank}>
              <td style={{ ...td, color: afColors.heading, fontFamily: afFonts.display }}>{r.rank}</td>
              <td style={td}>{r.team_name}</td>
              <td style={td}>{r.matches_played}</td>
              <td style={td}>{r.wins}</td>
              <td style={td}>{r.draws}</td>
              <td style={td}>{r.losses}</td>
              <td style={td}>{r.goal_difference >= 0 ? `+${r.goal_difference}` : r.goal_difference}</td>
              <td style={{ ...td, color: afColors.accent, fontFamily: afFonts.display }}>{r.points}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <button
        style={{
          marginTop: 24, fontFamily: afFonts.display, fontSize: afType.button.size,
          color: afColors.accent, background: afColors.accentSoft,
          border: `1px solid ${afColors.accentBorder}`, borderRadius: afSpacing.radius,
          padding: afSpacing.buttonPadding, cursor: 'pointer',
        }}
      >
        VIEW PUBLIC LEADERBOARD
      </button>
    </div>
  );
}

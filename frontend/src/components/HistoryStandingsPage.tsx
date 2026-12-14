import { useEffect, useState } from 'react';
import Container from '@cloudscape-design/components/container';
import Header from '@cloudscape-design/components/header';
import Box from '@cloudscape-design/components/box';
import SpaceBetween from '@cloudscape-design/components/space-between';
import Table from '@cloudscape-design/components/table';
import StatusIndicator from '@cloudscape-design/components/status-indicator';
import Input from '@cloudscape-design/components/input';
import Button from '@cloudscape-design/components/button';
import type { MatchHistoryItem, StandingRow } from '../services/afApi';

/**
 * Task 10A.3 — the player's match history + a tournament standings/leaderboard.
 *
 * History lists the caller's past matches (owner-scoped). Standings render the
 * 3/1/0 ranking with team cosmetics. Data access is injected (`api`) so the page
 * tests offline; standings are looked up by a tournament id the player enters
 * (or the one bound by the container).
 */

export interface HistoryStandingsApi {
  listMatches(): Promise<MatchHistoryItem[]>;
  standings(tournamentId: string): Promise<StandingRow[]>;
}

function scoreLabel(m: MatchHistoryItem): string {
  if (!m.result) return '—';
  return `${m.result.home_score} : ${m.result.away_score}`;
}

export function HistoryStandingsPage({ api, defaultTournamentId = '', hideTournamentInput = false }: {
  api: HistoryStandingsApi; defaultTournamentId?: string; hideTournamentInput?: boolean;
}) {
  const [matches, setMatches] = useState<MatchHistoryItem[]>([]);
  const [loadingHistory, setLoadingHistory] = useState(true);
  const [tournamentId, setTournamentId] = useState(defaultTournamentId);
  const [standings, setStandings] = useState<StandingRow[]>([]);
  const [loadingStandings, setLoadingStandings] = useState(false);
  const [standingsError, setStandingsError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const items = await api.listMatches();
        if (!cancelled) setMatches(items);
      } finally {
        if (!cancelled) setLoadingHistory(false);
      }
    })();
    return () => { cancelled = true; };
  }, [api]);

  const loadStandings = async () => {
    if (!tournamentId.trim()) return;
    setLoadingStandings(true); setStandingsError(null);
    try {
      setStandings(await api.standings(tournamentId.trim()));
    } catch (e) {
      setStandingsError(String((e as Error).message));
    } finally {
      setLoadingStandings(false);
    }
  };

  // When the container resolves the player's tournament id (async), sync it into
  // the field and auto-load that leaderboard.
  useEffect(() => {
    if (!defaultTournamentId) return;
    setTournamentId(defaultTournamentId);
    (async () => {
      setLoadingStandings(true); setStandingsError(null);
      try {
        setStandings(await api.standings(defaultTournamentId));
      } catch (e) {
        setStandingsError(String((e as Error).message));
      } finally {
        setLoadingStandings(false);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [defaultTournamentId]);

  return (
    <SpaceBetween size="l">
      <Container header={<Header variant="h1" counter={`(${matches.length})`}>Match history</Header>}>
        <Table
          loading={loadingHistory}
          variant="embedded"
          items={matches}
          empty={<Box textAlign="center" color="text-body-secondary">No matches yet — play one!</Box>}
          columnDefinitions={[
            { id: 'teams', header: 'Match', cell: (m) => `${m.home_team_name} vs ${m.away_team_name}` },
            { id: 'score', header: 'Score', cell: (m) => scoreLabel(m) },
            {
              id: 'status', header: 'Status',
              cell: (m) => (
                <StatusIndicator type={m.status === 'completed' ? 'success' : m.status === 'failed' ? 'error' : 'in-progress'}>
                  {m.status}
                </StatusIndicator>
              ),
            },
            { id: 'kind', header: 'Kind', cell: (m) => (m.is_practice ? 'Practice' : 'Tournament') },
          ]}
          ariaLabels={{ tableLabel: 'Match history' }}
        />
      </Container>

      <Container header={<Header variant="h1" description="3 points per win, 1 per draw, 0 per loss.">Standings</Header>}>
        <SpaceBetween size="m">
          {!hideTournamentInput && (
            <SpaceBetween direction="horizontal" size="xs">
              <Input value={tournamentId} placeholder="tournament id"
                onChange={({ detail }) => setTournamentId(detail.value)} />
              <Button onClick={loadStandings} loading={loadingStandings}>Load leaderboard</Button>
            </SpaceBetween>
          )}
          {standingsError && <StatusIndicator type="error">{standingsError}</StatusIndicator>}
          <Table
            variant="embedded"
            loading={loadingStandings}
            items={standings}
            empty={
              <Box textAlign="center" color="text-body-secondary">
                {hideTournamentInput
                  ? 'No standings yet for your tournament.'
                  : 'Enter a tournament id to see its leaderboard.'}
              </Box>
            }
            columnDefinitions={[
              { id: 'rank', header: '#', cell: (r) => r.rank },
              { id: 'team', header: 'Team', cell: (r) => r.team_name },
              { id: 'p', header: 'P', cell: (r) => r.matches_played },
              { id: 'w', header: 'W', cell: (r) => r.wins },
              { id: 'd', header: 'D', cell: (r) => r.draws },
              { id: 'l', header: 'L', cell: (r) => r.losses },
              { id: 'gd', header: 'GD', cell: (r) => (r.goal_difference >= 0 ? `+${r.goal_difference}` : r.goal_difference) },
              { id: 'pts', header: 'PTS', cell: (r) => r.points },
            ]}
            ariaLabels={{ tableLabel: 'Standings' }}
          />
        </SpaceBetween>
      </Container>
    </SpaceBetween>
  );
}

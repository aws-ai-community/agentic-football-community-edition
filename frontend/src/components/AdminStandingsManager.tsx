import { useEffect, useState, useCallback } from 'react';
import Container from '@cloudscape-design/components/container';
import Header from '@cloudscape-design/components/header';
import Box from '@cloudscape-design/components/box';
import SpaceBetween from '@cloudscape-design/components/space-between';
import Table from '@cloudscape-design/components/table';
import Button from '@cloudscape-design/components/button';
import Input from '@cloudscape-design/components/input';
import Modal from '@cloudscape-design/components/modal';
import StatusIndicator from '@cloudscape-design/components/status-indicator';
import Alert from '@cloudscape-design/components/alert';
import type { AdminMatch, StandingRow, TournamentSummary } from '../services/afApi';

/**
 * A4 — admin standings management.
 *
 * Pick any tournament (dropdown of all leaderboards), see its matches + current
 * standings, and void or correct a result. Standings are recomputed server-side
 * from the match records, so the table refreshes with the authoritative values.
 * Data access is injected so the component tests offline.
 */
export interface AdminStandingsApi {
  listTournaments(): Promise<TournamentSummary[]>;
  standings(tournamentId: string): Promise<StandingRow[]>;
  listMatches(tournamentId: string): Promise<AdminMatch[]>;
  voidMatch(matchId: string): Promise<StandingRow[]>;
  correctMatch(matchId: string, home: number, away: number): Promise<StandingRow[]>;
}

function scoreLabel(m: AdminMatch): string {
  return m.result ? `${m.result.home_score} : ${m.result.away_score}` : '—';
}

export function AdminStandingsManager({ api }: { api: AdminStandingsApi }) {
  const [tournaments, setTournaments] = useState<TournamentSummary[]>([]);
  const [tid, setTid] = useState<string | null>(null);
  const [matches, setMatches] = useState<AdminMatch[]>([]);
  const [standings, setStandings] = useState<StandingRow[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Correction modal state.
  const [editing, setEditing] = useState<AdminMatch | null>(null);
  const [home, setHome] = useState('0');
  const [away, setAway] = useState('0');

  useEffect(() => {
    (async () => {
      try { setTournaments(await api.listTournaments()); }
      catch (e) { setError(String((e as Error).message)); }
    })();
  }, [api]);

  const loadFor = useCallback(async (id: string) => {
    setBusy(true); setError(null);
    try {
      const [m, s] = await Promise.all([api.listMatches(id), api.standings(id)]);
      setMatches(m); setStandings(s);
    } catch (e) {
      setError(String((e as Error).message));
    } finally {
      setBusy(false);
    }
  }, [api]);

  const pick = (id: string) => { setTid(id); loadFor(id); };

  const doVoid = (m: AdminMatch) => (async () => {
    setBusy(true); setError(null);
    try {
      const rows = await api.voidMatch(m.match_id);
      setStandings(rows);
      if (tid) await loadFor(tid);
    } catch (e) { setError(String((e as Error).message)); } finally { setBusy(false); }
  })();

  const openCorrect = (m: AdminMatch) => {
    setEditing(m);
    setHome(String(m.result?.home_score ?? 0));
    setAway(String(m.result?.away_score ?? 0));
  };

  const saveCorrect = async () => {
    if (!editing) return;
    setBusy(true); setError(null);
    try {
      const rows = await api.correctMatch(editing.match_id, parseInt(home, 10) || 0, parseInt(away, 10) || 0);
      setStandings(rows);
      setEditing(null);
      if (tid) await loadFor(tid);
    } catch (e) { setError(String((e as Error).message)); } finally { setBusy(false); }
  };

  return (
    <SpaceBetween size="l">
      {error && <Alert type="error" dismissible onDismiss={() => setError(null)}>{error}</Alert>}

      <Table
        variant="embedded"
        selectionType="single"
        trackBy="tournament_id"
        selectedItems={tournaments.filter((t) => t.tournament_id === tid)}
        onSelectionChange={({ detail }) => { const t = detail.selectedItems[0]; if (t) pick(t.tournament_id); }}
        items={tournaments}
        header={<Header counter={`(${tournaments.length})`} description="Pick a tournament to review and correct results.">Leaderboards</Header>}
        empty={<Box textAlign="center" color="text-body-secondary">No tournaments yet.</Box>}
        columnDefinitions={[
          { id: 'name', header: 'Tournament', cell: (t) => t.name },
          { id: 'status', header: 'Status', cell: (t) => t.status },
        ]}
        ariaLabels={{
          tableLabel: 'Leaderboards',
          selectionGroupLabel: 'Tournament selection',
          allItemsSelectionLabel: () => 'select all',
          itemSelectionLabel: (_s, t) => `select ${t.name}`,
        }}
      />

      {tid && (
        <Container header={<Header variant="h2" counter={`(${matches.length})`}>Matches</Header>}>
          <Table
            variant="embedded"
            loading={busy}
            items={matches}
            empty={<Box textAlign="center" color="text-body-secondary">No matches in this tournament.</Box>}
            columnDefinitions={[
              { id: 'teams', header: 'Match', cell: (m) => `${m.home_team_name} vs ${m.away_team_name}` },
              { id: 'score', header: 'Score', cell: (m) => scoreLabel(m) },
              {
                id: 'status', header: 'Status',
                cell: (m) => (
                  <StatusIndicator type={m.status === 'completed' ? 'success' : m.status === 'voided' ? 'stopped' : 'in-progress'}>
                    {m.status}
                  </StatusIndicator>
                ),
              },
              {
                id: 'actions', header: 'Actions',
                cell: (m) => (
                  <SpaceBetween direction="horizontal" size="xs">
                    <Button variant="inline-link" onClick={() => openCorrect(m)}>Correct</Button>
                    <Button variant="inline-link" disabled={m.status === 'voided'} onClick={() => doVoid(m)}>Void</Button>
                  </SpaceBetween>
                ),
              },
            ]}
            ariaLabels={{ tableLabel: 'Tournament matches' }}
          />
        </Container>
      )}

      {tid && (
        <Container header={<Header variant="h2" description="Recomputed from match results.">Standings</Header>}>
          <Table
            variant="embedded"
            items={standings}
            empty={<Box textAlign="center" color="text-body-secondary">No standings yet.</Box>}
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
        </Container>
      )}

      <Modal
        visible={editing !== null}
        onDismiss={() => setEditing(null)}
        header="Correct result"
        footer={
          <Box float="right">
            <SpaceBetween direction="horizontal" size="xs">
              <Button variant="link" onClick={() => setEditing(null)}>Cancel</Button>
              <Button variant="primary" loading={busy} onClick={saveCorrect}>Save result</Button>
            </SpaceBetween>
          </Box>
        }
      >
        {editing && (
          <SpaceBetween size="m">
            <Box>{editing.home_team_name} vs {editing.away_team_name}</Box>
            <SpaceBetween direction="horizontal" size="xs">
              <Input type="number" value={home} onChange={({ detail }) => setHome(detail.value)} ariaLabel="home score" />
              <Box variant="span">:</Box>
              <Input type="number" value={away} onChange={({ detail }) => setAway(detail.value)} ariaLabel="away score" />
            </SpaceBetween>
          </SpaceBetween>
        )}
      </Modal>
    </SpaceBetween>
  );
}

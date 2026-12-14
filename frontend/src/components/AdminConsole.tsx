import { useEffect, useState, useCallback } from 'react';
import Container from '@cloudscape-design/components/container';
import Header from '@cloudscape-design/components/header';
import Box from '@cloudscape-design/components/box';
import SpaceBetween from '@cloudscape-design/components/space-between';
import FormField from '@cloudscape-design/components/form-field';
import Input from '@cloudscape-design/components/input';
import Button from '@cloudscape-design/components/button';
import Select from '@cloudscape-design/components/select';
import Table from '@cloudscape-design/components/table';
import Alert from '@cloudscape-design/components/alert';
import StatusIndicator from '@cloudscape-design/components/status-indicator';
import type { StatusIndicatorProps } from '@cloudscape-design/components/status-indicator';

/**
 * Task 10A.4 (+ live fix) — admin console: create/manage tournaments (lifecycle),
 * mint + list team codes, and get the public leaderboard link. Loads existing
 * tournaments on mount (so they persist across logins) and lets the admin pick
 * one to manage. Admin-only (gated by the container; the backend enforces the
 * admin group).
 */

export const TOURNAMENT_STATES = ['draft', 'registration', 'in_progress', 'completed', 'archived'];

export interface AdminTournament {
  tournament_id: string;
  name: string;
  status: string;
  event_code?: string;
  public_slug?: string | null;
}

export interface AdminConsoleApi {
  listTournaments(): Promise<AdminTournament[]>;
  createTournament(name: string): Promise<{ tournament_id: string; status: string; event_code: string; name?: string }>;
  setStatus(id: string, status: string): Promise<{ status: string }>;
  publicLink(id: string): Promise<{ slug: string; url: string }>;
  mintTeamCode(id: string, name?: string): Promise<{ team_id: string; team_code: string; name: string }>;
  mintTeamCodesBulk(id: string, count: number): Promise<{ team_id: string; team_code: string; name: string }[]>;
  listTeamCodes(id: string): Promise<{ team_id: string; name: string; team_code: string }[]>;
}

interface Selected {
  tournament_id: string;
  name: string;
  status: string;
  event_code?: string;
}

export function AdminConsole({ api }: { api: AdminConsoleApi }) {
  const [tournaments, setTournaments] = useState<AdminTournament[]>([]);
  const [loadingList, setLoadingList] = useState(true);
  const [name, setName] = useState('');
  const [selected, setSelected] = useState<Selected | null>(null);
  const [codes, setCodes] = useState<{ team_id: string; name: string; team_code: string }[]>([]);
  const [publicUrl, setPublicUrl] = useState<string | null>(null);
  const [teamName, setTeamName] = useState('');
  const [bulkCount, setBulkCount] = useState('8');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const wrap = async (fn: () => Promise<void>) => {
    setBusy(true); setError(null);
    try { await fn(); } catch (e) { setError(String((e as Error).message)); } finally { setBusy(false); }
  };

  const refreshList = useCallback(async () => {
    setLoadingList(true);
    try {
      setTournaments(await api.listTournaments());
    } catch (e) {
      setError(String((e as Error).message));
    } finally {
      setLoadingList(false);
    }
  }, [api]);

  useEffect(() => { refreshList(); }, [refreshList]);

  // When a tournament is selected, load its team codes + any public link.
  const selectTournament = (t: AdminTournament | null) => wrap(async () => {
    setPublicUrl(null);
    setCodes([]);
    if (!t) { setSelected(null); return; }
    setSelected({ tournament_id: t.tournament_id, name: t.name, status: t.status, event_code: t.event_code });
    setCodes(await api.listTeamCodes(t.tournament_id));
  });

  const create = () => wrap(async () => {
    const t = await api.createTournament(name.trim());
    setName('');
    await refreshList();
    await selectTournament({
      tournament_id: t.tournament_id, name: t.name ?? name.trim(),
      status: t.status, event_code: t.event_code,
    });
  });

  const advance = (to: string) => wrap(async () => {
    if (!selected) return;
    const r = await api.setStatus(selected.tournament_id, to);
    setSelected({ ...selected, status: r.status });
    await refreshList();
  });

  const mint = () => wrap(async () => {
    if (!selected) return;
    await api.mintTeamCode(selected.tournament_id, teamName.trim() || undefined);
    setCodes(await api.listTeamCodes(selected.tournament_id));
    setTeamName('');
  });

  const mintBulk = () => wrap(async () => {
    if (!selected) return;
    const n = Math.max(1, Math.min(50, parseInt(bulkCount, 10) || 0));
    await api.mintTeamCodesBulk(selected.tournament_id, n);
    setCodes(await api.listTeamCodes(selected.tournament_id));
  });

  const getLink = () => wrap(async () => {
    if (!selected) return;
    const l = await api.publicLink(selected.tournament_id);
    setPublicUrl(l.url);
  });

  return (
    <SpaceBetween size="l">
      {error && <Alert type="error" dismissible onDismiss={() => setError(null)}>{error}</Alert>}

      <Container header={
        <Header variant="h1" description="Create a tournament players join with a team code, and manage existing ones.">
          Admin — tournaments
        </Header>
      }>
        <SpaceBetween size="m">
          <FormField label="Create a tournament">
            <SpaceBetween direction="horizontal" size="xs">
              <Input value={name} placeholder="e.g. AFC August" onChange={({ detail }) => setName(detail.value)} />
              <Button variant="primary" disabled={!name.trim() || busy} onClick={create}>Create</Button>
            </SpaceBetween>
          </FormField>

          <Table
            variant="embedded"
            loading={loadingList}
            selectionType="single"
            trackBy="tournament_id"
            selectedItems={tournaments.filter((t) => t.tournament_id === selected?.tournament_id)}
            onSelectionChange={({ detail }) => selectTournament(detail.selectedItems[0] ?? null)}
            items={tournaments}
            header={<Header counter={`(${tournaments.length})`}>Competitions</Header>}
            empty={<Box textAlign="center" color="text-body-secondary">No tournaments yet — create one above.</Box>}
            columnDefinitions={[
              { id: 'name', header: 'Name', cell: (t) => t.name },
              {
                id: 'status', header: 'Status',
                cell: (t) => <StatusIndicator type={statusIndicator(t.status)}>{t.status}</StatusIndicator>,
              },
              { id: 'event', header: 'Event code', cell: (t) => <Box variant="samp">{t.event_code || '—'}</Box> },
              { id: 'public', header: 'Public link', cell: (t) => (t.public_slug ? 'Published' : '—') },
            ]}
            ariaLabels={{
              tableLabel: 'Competitions',
              selectionGroupLabel: 'Tournament selection',
              allItemsSelectionLabel: () => 'select all',
              itemSelectionLabel: (_s, t) => `select ${t.name}`,
            }}
          />

          {selected && (
            <Box>
              <SpaceBetween size="s">
                <StatusIndicator type="success">
                  {`${selected.name} — status: ${selected.status}`}
                  {selected.event_code ? ` — event code: ${selected.event_code}` : ''}
                </StatusIndicator>
                <FormField label="Advance lifecycle">
                  <SpaceBetween direction="horizontal" size="xs">
                    <Select
                      selectedOption={{ label: selected.status, value: selected.status }}
                      options={TOURNAMENT_STATES.map((s) => ({ label: s, value: s }))}
                      onChange={({ detail }) => advance(detail.selectedOption.value!)}
                    />
                    <Button onClick={getLink} disabled={busy}>Public leaderboard link</Button>
                  </SpaceBetween>
                </FormField>
                {publicUrl && <StatusIndicator type="info">{`Public link: ${publicUrl}`}</StatusIndicator>}
              </SpaceBetween>
            </Box>
          )}
        </SpaceBetween>
      </Container>

      {selected && (
        <Container header={<Header variant="h2">Team codes</Header>}>
          <SpaceBetween size="m">
            <FormField label="Mint a team code" description="Share the code with a player to register their team.">
              <SpaceBetween direction="horizontal" size="xs">
                <Input value={teamName} placeholder="team name (optional)" onChange={({ detail }) => setTeamName(detail.value)} />
                <Button disabled={busy} onClick={mint}>Mint code</Button>
              </SpaceBetween>
            </FormField>
            <FormField
              label="Mint several at once"
              description="Auto-generates distinct friendly team names (e.g. Atlas Crocodiles) — one code each.">
              <SpaceBetween direction="horizontal" size="xs">
                <Input
                  type="number"
                  value={bulkCount}
                  inputMode="numeric"
                  onChange={({ detail }) => setBulkCount(detail.value)}
                />
                <Button disabled={busy} onClick={mintBulk}>Mint team codes</Button>
              </SpaceBetween>
            </FormField>
            <Table
              variant="embedded"
              items={codes}
              empty={<Box textAlign="center" color="text-body-secondary">No team codes minted yet.</Box>}
              columnDefinitions={[
                { id: 'name', header: 'Team', cell: (c) => c.name },
                { id: 'code', header: 'Team code', cell: (c) => <Box variant="samp">{c.team_code}</Box> },
              ]}
              ariaLabels={{ tableLabel: 'Team codes' }}
            />
          </SpaceBetween>
        </Container>
      )}
    </SpaceBetween>
  );
}

function statusIndicator(status: string): StatusIndicatorProps.Type {
  switch (status) {
    case 'in_progress': return 'in-progress';
    case 'completed': return 'success';
    case 'archived': return 'stopped';
    case 'registration': return 'info';
    default: return 'pending';
  }
}

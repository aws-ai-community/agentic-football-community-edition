import { useEffect, useState } from 'react';
import Box from '@cloudscape-design/components/box';
import Spinner from '@cloudscape-design/components/spinner';
import Alert from '@cloudscape-design/components/alert';
import Container from '@cloudscape-design/components/container';
import Header from '@cloudscape-design/components/header';
import SpaceBetween from '@cloudscape-design/components/space-between';
import { useAuth } from '../contexts/AuthProvider';
import { afApi } from '../services/afApi';
import { TeamPage, type TeamPageApi as PageApi } from './TeamPage';

/**
 * Task 10A.1 (+ live fix) — resolves the caller's team and binds a live
 * `TeamPageApi` adapter (afApi + the session token) for TeamPage. Admins don't
 * own a team (they run tournaments) so they get guidance pointing at the
 * team-code model; a player whose team can't be found gets a clear message
 * instead of a blank page. Keeps TeamPage itself pure/injected for testing.
 */
export function TeamPageContainer() {
  const { getAccessToken, sessionKind } = useAuth();
  const [teamId, setTeamId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    // Admins run tournaments; they don't own a playable team. Skip the lookup.
    if (sessionKind === 'admin') { setLoading(false); return; }
    (async () => {
      try {
        const token = await getAccessToken();
        const { items } = await afApi.listMyTeams(token);
        if (!cancelled) setTeamId(items[0]?.team_id ?? null);
      } catch (e) {
        if (!cancelled) { setTeamId(null); setError(String((e as Error).message)); }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [getAccessToken, sessionKind]);

  if (loading) return <Box textAlign="center" padding={{ vertical: 'xl' }}><Spinner /> Loading…</Box>;

  // Admin session: no team to manage — point them at the team-code model.
  if (sessionKind === 'admin') {
    return (
      <Container header={<Header variant="h1">My Team</Header>}>
        <SpaceBetween size="m">
          <Alert type="info" header="Admins run tournaments, players run teams">
            You’re signed in as an administrator. Admins create tournaments and mint team codes
            (see <b>Admin</b>). Teams are owned by <b>players</b>, who sign in with a team code.
            To manage a team, sign out and use the “Player (team code)” tab on the sign-in screen.
          </Alert>
        </SpaceBetween>
      </Container>
    );
  }

  // Player session with no team yet (shouldn't normally happen — a team code maps
  // to a team — but handle it gracefully instead of a blank page).
  if (!teamId) {
    return (
      <Container header={<Header variant="h1">My Team</Header>}>
        <SpaceBetween size="m">
          {error && <Alert type="error">{error}</Alert>}
          <Alert type="warning" header="No team found for this session">
            We couldn’t find a team for your login. Your team code may be invalid or its
            tournament may have been archived. Try signing in again with your team code.
          </Alert>
        </SpaceBetween>
      </Container>
    );
  }

  const api: PageApi = {
    getTeam: async () => afApi.getTeam(await getAccessToken(), teamId),
    editTeam: async (patch) => { await afApi.editTeam(await getAccessToken(), teamId, patch); },
    setSlot: async (position, arn) => { await afApi.setAgentSlot(await getAccessToken(), teamId, position, arn); },
    updateAgent: async (position, patch) => { await afApi.updateAgent(await getAccessToken(), teamId, position, patch); },
    fitnessTest: async (position) => afApi.fitnessTest(await getAccessToken(), teamId, position),
    agentMetrics: async (position) => afApi.agentMetrics(await getAccessToken(), teamId, position),
  };
  return <TeamPage api={api} />;
}

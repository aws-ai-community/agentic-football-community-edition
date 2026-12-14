import { useEffect, useState } from 'react';
import Container from '@cloudscape-design/components/container';
import Header from '@cloudscape-design/components/header';
import Box from '@cloudscape-design/components/box';
import Alert from '@cloudscape-design/components/alert';
import { useAuth } from '../contexts/AuthProvider';
import { afApi } from '../services/afApi';
import { isAdminToken } from '../services/adminAuth';
import { AdminConsole, type AdminConsoleApi } from './AdminConsole';

/**
 * Task 10A.4 — binds the live AdminConsoleApi (afApi + Cognito id token) and
 * gates the admin console behind the caller's `cognito:groups` claim.
 *
 * The gate here is UX only (hide admin views from non-admins). The real
 * security boundary is the backend `requireAdmin` check on every /admin route
 * (Req 6.1.5 / 9.1.5); a non-admin who forces the route still gets 403s.
 */
export function AdminConsoleContainer() {
  const { getAccessToken } = useAuth();
  const [allowed, setAllowed] = useState<boolean | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const token = await getAccessToken();
        if (!cancelled) setAllowed(isAdminToken(token));
      } catch {
        if (!cancelled) setAllowed(false);
      }
    })();
    return () => { cancelled = true; };
  }, [getAccessToken]);

  if (allowed === null) {
    return (
      <Container header={<Header variant="h1">Admin</Header>}>
        <Box variant="p">Checking permissions…</Box>
      </Container>
    );
  }

  if (!allowed) {
    return (
      <Container header={<Header variant="h1">Admin</Header>}>
        <Alert type="warning" header="Admins only">
          This area is restricted to tournament administrators. If you believe you should
          have access, ask an administrator to add you to the admin group.
        </Alert>
      </Container>
    );
  }

  const api: AdminConsoleApi = {
    listTournaments: async () =>
      (await afApi.listTournaments(await getAccessToken())).items,
    createTournament: async (name) =>
      afApi.createTournament(await getAccessToken(), { name }),
    setStatus: async (id, status) =>
      afApi.setTournamentStatus(await getAccessToken(), id, status),
    publicLink: async (id) =>
      afApi.tournamentPublicLink(await getAccessToken(), id),
    mintTeamCode: async (id, name) =>
      afApi.mintTeamCode(await getAccessToken(), id, name),
    mintTeamCodesBulk: async (id, count) =>
      (await afApi.mintTeamCodesBulk(await getAccessToken(), id, count)).items,
    listTeamCodes: async (id) =>
      (await afApi.listTeamCodes(await getAccessToken(), id)).items,
  };

  return <AdminConsole api={api} />;
}

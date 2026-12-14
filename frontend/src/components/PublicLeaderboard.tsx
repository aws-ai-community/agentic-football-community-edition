import { useEffect, useState } from 'react';
import { useParams } from 'react-router';
import Container from '@cloudscape-design/components/container';
import Header from '@cloudscape-design/components/header';
import Box from '@cloudscape-design/components/box';
import SpaceBetween from '@cloudscape-design/components/space-between';
import Table from '@cloudscape-design/components/table';
import Alert from '@cloudscape-design/components/alert';
import Spinner from '@cloudscape-design/components/spinner';
import { afApi, type StandingRow } from '../services/afApi';

/**
 * Public leaderboard page for the shareable /e/:slug link (Req 9.1.3).
 *
 * Renders WITHOUT login — it's a read-only view anyone with the link can open.
 * Resolves the slug to a tournament + its 3/1/0 standings via the public
 * `standingsBySlug` endpoint (no auth). Standalone (its own centered layout, no
 * app nav) so it works before/without a session.
 */
export function PublicLeaderboard() {
  const { slug } = useParams<{ slug: string }>();
  const [name, setName] = useState('');
  const [rows, setRows] = useState<StandingRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      if (!slug) { setError('Missing leaderboard link.'); setLoading(false); return; }
      try {
        const r = await afApi.standingsBySlug(slug);
        if (cancelled) return;
        setName(r.name || 'Tournament');
        setRows(r.items ?? []);
      } catch (e: any) {
        if (!cancelled) setError(e?.status === 404 ? 'No leaderboard found for this link.' : (e?.message || 'Could not load the leaderboard.'));
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [slug]);

  return (
    <div style={{ display: 'flex', justifyContent: 'center', padding: '32px 16px', minHeight: '100vh' }}>
      <div style={{ width: '100%', maxWidth: '760px' }}>
        <SpaceBetween size="l">
          <Box textAlign="center">
            <Box variant="h1" fontSize="heading-xl">Agentic Football</Box>
            <Box variant="p" color="text-body-secondary">Community Edition — public leaderboard</Box>
          </Box>

          {loading && <Box textAlign="center" padding={{ vertical: 'xl' }}><Spinner /> Loading leaderboard…</Box>}

          {!loading && error && <Alert type="error" header="Leaderboard unavailable">{error}</Alert>}

          {!loading && !error && (
            <Container header={<Header variant="h2" description="3 points per win, 1 per draw, 0 per loss.">{name}</Header>}>
              <Table
                variant="embedded"
                items={rows}
                empty={<Box textAlign="center" color="text-body-secondary">No results yet — check back after matches are played.</Box>}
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
                ariaLabels={{ tableLabel: 'Leaderboard' }}
              />
            </Container>
          )}
        </SpaceBetween>
      </div>
    </div>
  );
}

import { useEffect, useState, useCallback } from 'react';
import Container from '@cloudscape-design/components/container';
import Header from '@cloudscape-design/components/header';
import Box from '@cloudscape-design/components/box';
import SpaceBetween from '@cloudscape-design/components/space-between';
import StatusIndicator from '@cloudscape-design/components/status-indicator';
import Alert from '@cloudscape-design/components/alert';
import { UnityMatchViewer, type MatchSide } from './UnityMatchViewer';
import { SummaryPanel, type SummaryPanelApi } from './SummaryPanel';

/**
 * Task 8.3 — live + replay match viewing (Track B).
 *
 * Live: polls the session until it reaches `in_progress`, then boots the Unity
 * viewer against the live Game Hub URL. Replay: for a `completed` match, boots
 * the viewer against the replay hub for the stored match. Surfaces
 * score/time/status and failure diagnostics (Req 6.5 / 7.5).
 *
 * The polling + hub-URL resolution are injected (`pollSession`, `hubUrlFor`) so
 * the page is testable without a network.
 */

export type SessionStatus = 'starting' | 'in_progress' | 'completed' | 'failed' | 'cancelled';

export interface SessionState {
  status: SessionStatus;
  match_id: string;
  result?: { home_score: number; away_score: number };
  error?: string;
}

export interface MatchViewerPageProps {
  sessionId: string;
  pollSession: (sessionId: string) => Promise<SessionState>;
  // Resolves the Game Hub URL for a match, launching the on-demand hub task if
  // needed (G2). Async because it may RunTask + return the wss:// URL.
  hubUrlFor: (matchId: string, mode: 'live' | 'replay') => Promise<string>;
  pollIntervalMs?: number;
  statusLabel?: Record<SessionStatus, string>;
  // Which side to watch the match as (home|away). Passed to the Unity viewer as
  // the `teamCode` it sends in its JOIN. Defaults to 'home'.
  side?: MatchSide;
  // When provided, a post-match AI summary panel (with the premium-model cost
  // warning, Task 10A.5) is shown once the match completes.
  summaryApi?: SummaryPanelApi;
}

const DEFAULT_LABELS: Record<SessionStatus, string> = {
  starting: 'Setting up the match…',
  in_progress: 'Match in progress',
  completed: 'Match complete',
  failed: 'Match failed',
  cancelled: 'Match cancelled',
};

function statusType(s: SessionStatus): 'in-progress' | 'success' | 'error' | 'stopped' {
  if (s === 'completed') return 'success';
  if (s === 'failed') return 'error';
  if (s === 'cancelled') return 'stopped';
  return 'in-progress';
}

export function MatchViewerPage({
  sessionId, pollSession, hubUrlFor, pollIntervalMs = 2000, statusLabel = DEFAULT_LABELS, summaryApi,
  side = 'home',
}: MatchViewerPageProps) {
  const [session, setSession] = useState<SessionState | null>(null);
  const [viewer, setViewer] = useState<{ matchId: string; server: string } | null>(null);

  const tick = useCallback(async () => {
    const s = await pollSession(sessionId);
    setSession(s);
    return s;
  }, [pollSession, sessionId]);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;

    const loop = async () => {
      const s = await tick();
      if (cancelled) return;
      // Boot the viewer as soon as the match exists. IMPORTANT: in the live
      // model the hub starts a match's simulation LAZILY when the Unity client
      // JOINS it — so the session only becomes `in_progress` AFTER the viewer
      // connects. Waiting for `in_progress` here would therefore deadlock
      // (viewer waits for the sim, sim waits for the viewer). So we boot the
      // viewer on `starting` too; Unity connecting is what kicks off the sim.
      // A `completed` match is replay from S3.
      if (!viewer && (s.status === 'starting' || s.status === 'in_progress' || s.status === 'completed')) {
        const mode = s.status === 'completed' ? 'replay' : 'live';
        const server = await hubUrlFor(s.match_id, mode);
        if (cancelled) return;
        setViewer({ matchId: s.match_id, server });
      }
      // keep polling until terminal
      if (s.status === 'starting' || s.status === 'in_progress') {
        timer = setTimeout(loop, pollIntervalMs);
      }
    };
    loop();
    return () => { cancelled = true; clearTimeout(timer); };
  }, [tick, hubUrlFor, pollIntervalMs, viewer]);

  const score = session?.result;

  return (
    <Container header={<Header variant="h1">Match</Header>}>
      <SpaceBetween size="m">
        {session && (
          <StatusIndicator type={statusType(session.status)}>
            {statusLabel[session.status]}
            {score ? ` — ${score.home_score} : ${score.away_score}` : ''}
          </StatusIndicator>
        )}

        {session?.status === 'failed' && (
          <Alert type="error" header="The match could not be completed">
            {session.error || 'An agent runtime was unreachable or the simulation failed.'}
          </Alert>
        )}

        {viewer ? (
          <UnityMatchViewer matchId={viewer.matchId} server={viewer.server} side={side} />
        ) : (
          <Box textAlign="center" padding={{ vertical: 'l' }} color="text-body-secondary">
            Waiting for the match to start…
          </Box>
        )}

        {summaryApi && session?.status === 'completed' && session.match_id && (
          <SummaryPanel matchId={session.match_id} api={summaryApi} />
        )}
      </SpaceBetween>
    </Container>
  );
}

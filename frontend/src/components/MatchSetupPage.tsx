import { useRef, useState } from 'react';
import Container from '@cloudscape-design/components/container';
import Header from '@cloudscape-design/components/header';
import Box from '@cloudscape-design/components/box';
import SpaceBetween from '@cloudscape-design/components/space-between';
import Tiles from '@cloudscape-design/components/tiles';
import Button from '@cloudscape-design/components/button';
import Alert from '@cloudscape-design/components/alert';
import { MatchViewerPage, type SessionState } from './MatchViewerPage';
import { CoachChatPanel } from './CoachChatPanel';
import type { SummaryPanelApi } from './SummaryPanel';
import type { BotKey } from '../services/afApi';
import type { MatchSide } from './UnityMatchViewer';

/**
 * Task 10A.2 — match setup + live match view.
 *
 * Pick a bundled bot opponent, start a practice match, then watch it live via
 * the Track B viewer (MatchViewerPage). A coach-chat input posts instructions to
 * the running match (delivered to the player's agents next tick). Async status +
 * failure diagnostics come from MatchViewerPage's session polling.
 *
 * Data access is injected (`api`) so this tests offline.
 */

export const BOT_OPTIONS: { key: BotKey; label: string; blurb: string }[] = [
  { key: 'balanced', label: 'The Benchmark FC', blurb: 'Balanced.  Solid fundamentals - plays through the midfield, holds shape, finishes cleanly' },
  { key: 'aggressive', label: 'Total Attack United', blurb: 'Aggressive.  Presses high, commits numbers forward, takes risks for early goals.' },
  { key: 'defensive', label: 'Fort Knox Athletic', blurb: 'Defensive. Compact, disciplined, and lethal on the counter-attack.' },
];

export interface MatchSetupApi {
  start(botKey: BotKey): Promise<{ match_id: string; session_id: string }>;
  pollSession(sessionId: string): Promise<SessionState>;
  hubUrlFor(matchId: string, mode: 'live' | 'replay'): Promise<string>;
  postCoachChat(matchId: string, text: string): Promise<void>;
  // Post-match AI summary (model selection + premium cost warning, Task 10A.5).
  summary: SummaryPanelApi;
}

// Which side to watch the match as. Your team is always the HOME side in a
// practice match (the hub builds `home` from your team and `away` from the
// bot); 'away' flips the viewing perspective to the bot's side.
export const SIDE_OPTIONS: { value: MatchSide; label: string; description: string }[] = [
  { value: 'home', label: 'Your team (home)', description: 'Watch from your side — your agents attack left to right.' },
  { value: 'away', label: 'Opponent (away)', description: "Watch from the bot's side instead." },
];

export function MatchSetupPage({ api }: { api: MatchSetupApi }) {
  const [bot, setBot] = useState<BotKey>('balanced');
  const [side, setSide] = useState<MatchSide>('home');
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [live, setLive] = useState<{ matchId: string; sessionId: string; side: MatchSide } | null>(null);
  // Re-entrancy guard: the `loading` prop disables the button on re-render, but
  // that's async — a double invocation (rapid double-click, or a React
  // StrictMode double-mount) can call start() twice before the first render,
  // each POSTing startPracticeMatch and spinning up a SEPARATE match+sim (two
  // matches were observed from one click, doubling the hub's agent load). A ref
  // flips synchronously, so the second call returns immediately.
  const startingRef = useRef(false);

  const start = async () => {
    if (startingRef.current) return;      // already starting a match — ignore
    startingRef.current = true;
    setStarting(true);
    setError(null);
    try {
      const { match_id, session_id } = await api.start(bot);
      setLive({ matchId: match_id, sessionId: session_id, side });
    } catch (e) {
      setError(String((e as Error).message));
    } finally {
      setStarting(false);
      startingRef.current = false;
    }
  };

  if (live) {
    return (
      <SpaceBetween size="l">
        <MatchViewerPage
          sessionId={live.sessionId}
          pollSession={api.pollSession}
          hubUrlFor={api.hubUrlFor}
          summaryApi={api.summary}
          side={live.side}
        />
        <CoachChatPanel onSend={(text) => api.postCoachChat(live.matchId, text)} />
        <Box>
          <Button onClick={() => setLive(null)}>Back to match setup</Button>
        </Box>
      </SpaceBetween>
    );
  }

  return (
    <Container header={
      <Header variant="h1" description="Pick a bot opponent and kick off a practice match.">
        New match
      </Header>
    }>
      <SpaceBetween size="l">
        {error && <Alert type="error" header="Could not start the match">{error}</Alert>}
        <Box>
          <Header variant="h3">Opponent</Header>
          <Tiles
            value={bot}
            onChange={({ detail }) => setBot(detail.value as BotKey)}
            items={BOT_OPTIONS.map((o) => ({
              value: o.key, label: o.label, description: o.blurb,
            }))}
          />
        </Box>
        <Box>
          <Header variant="h3">Watch as</Header>
          <Tiles
            value={side}
            onChange={({ detail }) => setSide(detail.value as MatchSide)}
            items={SIDE_OPTIONS.map((o) => ({
              value: o.value, label: o.label, description: o.description,
            }))}
          />
        </Box>
        <Button variant="primary" loading={starting} onClick={start}>
          Kick off
        </Button>
      </SpaceBetween>
    </Container>
  );
}

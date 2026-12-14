import { useEffect, useState } from 'react';
import Box from '@cloudscape-design/components/box';
import Spinner from '@cloudscape-design/components/spinner';
import Alert from '@cloudscape-design/components/alert';
import { useAuth } from '../contexts/AuthProvider';
import { getConfig } from '../config';
import { afApi, type BotKey } from '../services/afApi';
import { MatchSetupPage, type MatchSetupApi } from './MatchSetupPage';
import { EmptyTeamState } from './EmptyTeamState';
import Container from '@cloudscape-design/components/container';
import Header from '@cloudscape-design/components/header';

/**
 * Task 10A.2 — binds a live MatchSetupApi (afApi + Cognito token) and resolves
 * the caller's team. The Game Hub base comes from runtime config with a
 * localhost fallback for dev; the SPA stays decoupled from any specific hub URL.
 */

function hubBase(): string {
  // Prefer the deployed Game Hub base from runtime config (G2); then an explicit
  // override; then a dev default.
  const fromConfig = getConfig()?.GameHub?.url;
  if (fromConfig) return fromConfig;
  const w = (globalThis as any).__AF_HUB_BASE__;
  return typeof w === 'string' && w ? w : 'wss://localhost:8765';
}

export function MatchSetupContainer() {
  const { getAccessToken } = useAuth();
  const [teamId, setTeamId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const token = await getAccessToken();
        const { items } = await afApi.listMyTeams(token);
        if (!cancelled) setTeamId(items[0]?.team_id ?? null);
      } catch (e) {
        if (!cancelled) setErr(String((e as Error).message));
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [getAccessToken]);

  if (loading) return <Box textAlign="center" padding={{ vertical: 'xl' }}><Spinner /> Loading…</Box>;
  if (err) return <Alert type="error">{err}</Alert>;
  if (!teamId) {
    return <Container header={<Header variant="h1">New match</Header>}><EmptyTeamState /></Container>;
  }

  const api: MatchSetupApi = {
    start: async (bot: BotKey) => {
      const token = await getAccessToken();
      const { match_id, session_id } = await afApi.startPracticeMatch(token, teamId, bot);
      return { match_id, session_id };
    },
    pollSession: async (sessionId) => afApi.getSession(await getAccessToken(), sessionId),
    hubUrlFor: async (matchId) => {
      // Ensure the shared Game Hub is running AND READY before returning, so the
      // viewer only boots Unity once the hub can accept a WebSocket. The Fargate
      // hub cold-starts in ~25-30s — longer than the Unity client's internal
      // retry window (~15s) — so if we booted Unity against a still-booting hub
      // it would 503 a few times and give up on "Waiting for server". So we poll
      // startHub until `ready`, then hand the URL to Unity. `server` is the
      // host base (Unity appends /ISoccerGameHub/Connect + names the match in
      // its join), NOT host/matchId.
      const token = await getAccessToken();
      const deadline = Date.now() + 90_000;   // bounded; well past a cold start
      let lastUrl = '';
      while (Date.now() < deadline) {
        try {
          const { url, ready } = await afApi.startHub(token, matchId);
          if (url) lastUrl = url;
          if (ready && url) return url;
        } catch { /* transient — keep polling */ }
        await new Promise((r) => setTimeout(r, 3000));
      }
      // Timed out waiting for readiness — return whatever URL we last saw (the
      // viewer will still attempt; better than nothing) or the configured base.
      return lastUrl || hubBase();
    },
    postCoachChat: async (matchId, text) => { await afApi.postCoachChat(await getAccessToken(), matchId, text); },
    summary: {
      listModels: async () => afApi.listModels(await getAccessToken()),
      getSummary: async (matchId, model) => afApi.getSummary(await getAccessToken(), matchId, model),
    },
  };
  return <MatchSetupPage api={api} />;
}

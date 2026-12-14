import { useEffect, useState } from 'react';
import { useAuth } from '../contexts/AuthProvider';
import { afApi } from '../services/afApi';
import { HistoryStandingsPage, type HistoryStandingsApi } from './HistoryStandingsPage';
import { AdminStandingsManager, type AdminStandingsApi } from './AdminStandingsManager';

/**
 * Task 10A.3 (+ P8) — binds the live HistoryStandingsApi (afApi + token).
 * Standings reads are public (no token); match history is owner-scoped.
 *
 * P8: a player belongs to exactly one tournament, so we resolve their team's
 * tournament_id up front and hand it to the page as the default — the page then
 * auto-loads that leaderboard and hides the manual "type a tournament id" input.
 * Admins (no owned team) keep the manual lookup.
 */
export function HistoryStandingsContainer() {
  const { getAccessToken, sessionKind } = useAuth();
  const [defaultTournamentId, setDefaultTournamentId] = useState('');

  useEffect(() => {
    let cancelled = false;
    if (sessionKind === 'admin') return;   // admins have no single team/leaderboard
    (async () => {
      try {
        const token = await getAccessToken();
        const { items } = await afApi.listMyTeams(token);
        const tid = items[0]?.tournament_id;
        if (!cancelled && tid) setDefaultTournamentId(tid);
      } catch { /* leave manual entry as a fallback */ }
    })();
    return () => { cancelled = true; };
  }, [getAccessToken, sessionKind]);

  // Admins (A4): a dropdown of ALL leaderboards + the ability to void/correct
  // results, with standings recomputed server-side.
  if (sessionKind === 'admin') {
    const adminApi: AdminStandingsApi = {
      listTournaments: async () => (await afApi.listTournaments(await getAccessToken())).items,
      standings: async (tournamentId) => (await afApi.standings(tournamentId)).items,
      listMatches: async (tournamentId) => (await afApi.adminListMatches(await getAccessToken(), tournamentId)).items,
      voidMatch: async (matchId) => (await afApi.adminVoidMatch(await getAccessToken(), matchId)).standings,
      correctMatch: async (matchId, h, a) => (await afApi.adminCorrectMatch(await getAccessToken(), matchId, h, a)).standings,
    };
    return <AdminStandingsManager api={adminApi} />;
  }

  const api: HistoryStandingsApi = {
    listMatches: async () => (await afApi.listMatches(await getAccessToken())).items,
    standings: async (tournamentId) => (await afApi.standings(tournamentId)).items,
  };
  // Players get their resolved leaderboard with the picker hidden.
  return (
    <HistoryStandingsPage
      api={api}
      defaultTournamentId={defaultTournamentId}
      hideTournamentInput={!!defaultTournamentId}
    />
  );
}

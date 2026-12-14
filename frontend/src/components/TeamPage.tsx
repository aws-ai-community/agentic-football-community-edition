import { useEffect, useState, useCallback } from 'react';
import Container from '@cloudscape-design/components/container';
import Header from '@cloudscape-design/components/header';
import Box from '@cloudscape-design/components/box';
import SpaceBetween from '@cloudscape-design/components/space-between';
import ColumnLayout from '@cloudscape-design/components/column-layout';
import FormField from '@cloudscape-design/components/form-field';
import Input from '@cloudscape-design/components/input';
import Button from '@cloudscape-design/components/button';
import StatusIndicator from '@cloudscape-design/components/status-indicator';
import Alert from '@cloudscape-design/components/alert';
import Spinner from '@cloudscape-design/components/spinner';
import { EmptyTeamState } from './EmptyTeamState';
import { AvatarPickerModal, type AvatarSelection } from './AvatarPickerModal';
import { CoachPickerModal } from './CoachPickerModal';
import { FormationPickerModal, FormationPitch } from './FormationPickerModal';
import { RealAvatar } from './RealAvatar';
import {
  type TeamDetail, type FitnessResult, type AgentMetrics,
} from '../services/afApi';

// Default kit colours when a team hasn't picked one yet (outfield + keeper).
const DEFAULT_KIT = { primary: '#ECECEC', secondary: '#12ACEC' };
const DEFAULT_GK_KIT = { primary: '#40E0D0', secondary: '#808080' };
// Label-free kit swatch palette (team colours; any hex is valid on the backend).
const KIT_SWATCHES = ['#ECECEC', '#12ACEC', '#E23B3B', '#2ECC71', '#F1C40F', '#9B59B6', '#1B1B1B', '#E67E22'];

/**
 * Task 10A.1 — player team page.
 *
 * Shows team name + cosmetics, the formation picker (7 supported, default
 * 1-2-1), and the 5 agent-ARN slots with inline ARN validation + a per-slot
 * fitness-test button/status. When the player has no team / no agents, shows the
 * empty-team state linking to the deploy guide (Task 5.4).
 *
 * Data access is injected (`api`) so the page tests offline; the app supplies a
 * live adapter bound to `afApi` + the Cognito/team-code token.
 */

export const SUPPORTED_FORMATIONS = [
  '1-0-3', '1-1-2', '1-2-1', '2-0-2', '2-1-1', '3-0-1', '1-1-1-1', '4-0-0',
] as const;
export const POSITION_LABELS = ['GK', 'DEF', 'MID', 'FWD1', 'FWD2'];

const AGENTCORE_ARN_RE =
  /^arn:aws[a-z-]*:bedrock-agentcore:[a-z]{2}-[a-z]+-\d:\d{12}:runtime\/[A-Za-z0-9_.-]+$/;

export function isValidArn(arn: string): boolean {
  return AGENTCORE_ARN_RE.test(arn.trim());
}

export interface TeamPageApi {
  getTeam(): Promise<TeamDetail>;
  editTeam(patch: {
    name?: string; formation?: string; coach_name?: string; coach_appearance?: string | null;
    colors?: { primary: string; secondary: string } | null;
    gk_colors?: { primary: string; secondary: string } | null;
  }): Promise<void>;
  setSlot(position: number, agentArn: string | null): Promise<void>;
  updateAgent(position: number, patch: { name?: string; character?: string | null; skin_color?: string | null }): Promise<void>;
  fitnessTest(position: number): Promise<FitnessResult>;
  agentMetrics(position: number): Promise<AgentMetrics>;
}

interface SlotDraft {
  arn: string;
  name: string;
  character: string | null;
  skin_color: string | null;
}

export function TeamPage({ api }: { api: TeamPageApi }) {
  const [team, setTeam] = useState<TeamDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // Team-detail draft (name / coach / formation / coach appearance) with an
  // explicit Save button, so edits are intentional rather than save-on-blur.
  const [detail, setDetail] = useState<{
    name: string; coach_name: string; formation: string; coach_appearance: string | null;
    colors: { primary: string; secondary: string };
    gk_colors: { primary: string; secondary: string };
  } | null>(null);
  const [detailSaved, setDetailSaved] = useState(false);
  const [fitness, setFitness] = useState<Record<number, { busy?: boolean; result?: FitnessResult; error?: string }>>({});
  const [metrics, setMetrics] = useState<Record<number, AgentMetrics | undefined>>({});
  const [slotDraft, setSlotDraft] = useState<Record<number, SlotDraft>>({});
  const [slotSaving, setSlotSaving] = useState<Record<number, boolean>>({});
  const [testingAll, setTestingAll] = useState(false);
  // Which player's avatar picker is open (null = closed); and the formation modal.
  const [avatarFor, setAvatarFor] = useState<number | null>(null);
  const [formationOpen, setFormationOpen] = useState(false);
  const [coachOpen, setCoachOpen] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const t = await api.getTeam();
      setTeam(t);
      setDetail({
        name: t.name, coach_name: t.coach_name || '',
        formation: t.formation, coach_appearance: t.coach_appearance,
        colors: t.colors || DEFAULT_KIT,
        gk_colors: t.gk_colors || DEFAULT_GK_KIT,
      });
      const draft: Record<number, SlotDraft> = {};
      t.agents.forEach((a) => {
        draft[a.position] = {
          arn: a.agentArn || '', name: a.name || '',
          character: a.character, skin_color: a.skin_color,
        };
      });
      setSlotDraft(draft);
      // Best-effort: load recent usage metrics for slots that have an ARN.
      t.agents.filter((a) => a.agentArn).forEach((a) => {
        api.agentMetrics(a.position)
          .then((m) => setMetrics((prev) => ({ ...prev, [a.position]: m })))
          .catch(() => { /* metrics are best-effort; ignore */ });
      });
    } catch (e) {
      setError(String((e as Error).message));
    } finally {
      setLoading(false);
    }
  }, [api]);

  useEffect(() => { load(); }, [load]);

  if (loading) return <Box textAlign="center" padding={{ vertical: 'xl' }}><Spinner /> Loading team…</Box>;
  if (error) return <Alert type="error">{error}</Alert>;
  if (!team || !detail) return <Container header={<Header variant="h1">My Team</Header>}><EmptyTeamState /></Container>;
  const t = team;

  const hasAnyArn = t.agents.some((a) => a.agentArn);
  const kitStr = (c: { primary: string; secondary: string } | null) => `${c?.primary ?? ''}/${c?.secondary ?? ''}`;
  const detailDirty =
    detail.name !== t.name ||
    (detail.coach_name || '') !== (t.coach_name || '') ||
    detail.formation !== t.formation ||
    (detail.coach_appearance || null) !== (t.coach_appearance || null) ||
    kitStr(detail.colors) !== kitStr(t.colors || DEFAULT_KIT) ||
    kitStr(detail.gk_colors) !== kitStr(t.gk_colors || DEFAULT_GK_KIT);

  const saveDetails = async () => {
    if (!detail.name.trim()) return;
    setSaving(true); setDetailSaved(false);
    try {
      await api.editTeam({
        name: detail.name.trim(),
        coach_name: detail.coach_name.trim(),
        formation: detail.formation,
        coach_appearance: detail.coach_appearance,
        colors: detail.colors,
        gk_colors: detail.gk_colors,
      });
      await load();
      setDetailSaved(true);
    } finally { setSaving(false); }
  };

  // Player 0 (GK) wears the keeper kit; the 4 outfield players wear the team kit.
  const kitFor = (pos: number) => (pos === 0 ? detail.gk_colors : detail.colors);

  const patchSlot = (pos: number, patch: Partial<SlotDraft>) =>
    setSlotDraft((d) => ({ ...d, [pos]: { ...d[pos], ...patch } }));

  const saveSlot = async (position: number) => {
    const s = slotDraft[position];
    const arn = (s.arn || '').trim();
    if (arn && !isValidArn(arn)) return;   // inline-invalid: don't save
    setSlotSaving((m) => ({ ...m, [position]: true }));
    try {
      // Persist ARN + name + appearance in one call (backend accepts a subset).
      await api.setSlot(position, arn || null);
      await api.updateAgent(position, {
        name: s.name.trim() || undefined,
        character: s.character,
        skin_color: s.skin_color,
      });
      await load();
    } finally {
      setSlotSaving((m) => ({ ...m, [position]: false }));
    }
  };

  const runFitness = async (position: number) => {
    setFitness((f) => ({ ...f, [position]: { busy: true } }));
    try {
      const result = await api.fitnessTest(position);
      setFitness((f) => ({ ...f, [position]: { result } }));
    } catch (e) {
      setFitness((f) => ({ ...f, [position]: { error: String((e as Error).message) } }));
    }
  };

  // Test every slot that has a saved ARN, in parallel.
  const testAll = async () => {
    setTestingAll(true);
    const positions = [0, 1, 2, 3, 4].filter((p) => (t.agents.find((a) => a.position === p)?.agentArn));
    try {
      await Promise.all(positions.map((p) => runFitness(p)));
    } finally {
      setTestingAll(false);
    }
  };

  return (
    <SpaceBetween size="l">
      <Container header={
        <Header
          variant="h1"
          description="Name your team and coach, pick a formation, then register and test your 5 agents."
          actions={
            <SpaceBetween direction="horizontal" size="xs">
              {detailSaved && !detailDirty && <StatusIndicator type="success">Saved</StatusIndicator>}
              <Button variant="primary" loading={saving} disabled={!detailDirty || !detail.name.trim()}
                onClick={saveDetails}>Save changes</Button>
            </SpaceBetween>
          }
        >
          {t.name}
        </Header>
      }>
        <SpaceBetween size="m">
          <ColumnLayout columns={2}>
            <FormField label="Team name">
              <Input value={detail.name} onChange={({ detail: d }) => setDetail({ ...detail, name: d.value })} />
            </FormField>
            <FormField label="Formation" description="Default 1-2-1.">
              <SpaceBetween direction="horizontal" size="s">
                <FormationPitch formation={detail.formation as any} width={120} />
                <SpaceBetween size="xs">
                  <Box fontWeight="bold">{detail.formation}</Box>
                  <Button onClick={() => setFormationOpen(true)}>Change formation</Button>
                </SpaceBetween>
              </SpaceBetween>
            </FormField>
            <FormField label="Coach name">
              <Input value={detail.coach_name} onChange={({ detail: d }) => setDetail({ ...detail, coach_name: d.value })} />
            </FormField>
            <FormField label="Coach">
              <SpaceBetween direction="horizontal" size="s">
                {detail.coach_appearance
                  ? <img src={`/avatars/${detail.coach_appearance}.png`} alt="Coach"
                      style={{ width: 48, height: 48, objectFit: 'contain', borderRadius: 6, background: 'rgba(255,255,255,0.06)' }} />
                  : <div style={{ width: 48, height: 48, borderRadius: 6, background: 'rgba(255,255,255,0.1)' }} aria-hidden="true" />}
                <Button onClick={() => setCoachOpen(true)}>Choose coach</Button>
              </SpaceBetween>
            </FormField>
          </ColumnLayout>

          {/* Team kit (outfield) + keeper kit — label-free colour swatches. */}
          <ColumnLayout columns={2}>
            <FormField label="Team kit" description="Worn by your 4 outfield players.">
              <SpaceBetween size="xs">
                <KitSwatches label="Shirt" value={detail.colors.primary}
                  onChange={(c) => setDetail({ ...detail, colors: { ...detail.colors, primary: c } })} />
                <KitSwatches label="Shorts" value={detail.colors.secondary}
                  onChange={(c) => setDetail({ ...detail, colors: { ...detail.colors, secondary: c } })} />
              </SpaceBetween>
            </FormField>
            <FormField label="Keeper kit" description="Worn by your goalkeeper (player 0).">
              <SpaceBetween size="xs">
                <KitSwatches label="Shirt" value={detail.gk_colors.primary}
                  onChange={(c) => setDetail({ ...detail, gk_colors: { ...detail.gk_colors, primary: c } })} />
                <KitSwatches label="Shorts" value={detail.gk_colors.secondary}
                  onChange={(c) => setDetail({ ...detail, gk_colors: { ...detail.gk_colors, secondary: c } })} />
              </SpaceBetween>
            </FormField>
          </ColumnLayout>
          <StatusIndicator type={t.readiness.playable ? 'success' : 'warning'}>
            {t.readiness.playable
              ? 'Team is ready to play'
              : `Not playable — fill slots: ${t.readiness.missing.concat(t.readiness.invalid).map((p) => POSITION_LABELS[p]).join(', ')}`}
          </StatusIndicator>
        </SpaceBetween>
      </Container>

      <Container header={
        <Header
          variant="h2"
          description="Each player is one agent (GK = player 0). Set the ARN, then the name and look shown in-match."
          actions={
            <Button iconName="status-in-progress" loading={testingAll} disabled={!hasAnyArn || testingAll}
              onClick={testAll}>Test all agents</Button>
          }
        >
          Players
        </Header>
      }>
        {!hasAnyArn && <Box padding={{ bottom: 'm' }}><EmptyTeamState /></Box>}
        <SpaceBetween size="l">
          {[0, 1, 2, 3, 4].map((pos) => {
            const s = slotDraft[pos] ?? { arn: '', name: '', character: null, skin_color: null };
            const invalid = s.arn.trim().length > 0 && !isValidArn(s.arn);
            const fit = fitness[pos];
            return (
              <Container
                key={pos}
                variant="stacked"
                header={<Header variant="h3">{POSITION_LABELS[pos]} — player {pos}</Header>}
              >
                <SpaceBetween size="s">
                  <ColumnLayout columns={2}>
                    <FormField label="Player name">
                      <Input
                        value={s.name}
                        placeholder={`${POSITION_LABELS[pos]} 1`}
                        onChange={({ detail: d }) => patchSlot(pos, { name: d.value })}
                      />
                    </FormField>
                    <FormField label="Appearance" description={pos === 0 ? 'Goalkeeper' : undefined}>
                      <SpaceBetween direction="horizontal" size="s">
                        {s.character
                          ? <RealAvatar character={s.character} skin={s.skin_color ?? '#E7B98F'}
                              primary={kitFor(pos).primary} secondary={kitFor(pos).secondary} size={48} />
                          : <div style={{ width: 48, height: 48, borderRadius: 8, background: 'rgba(255,255,255,0.1)' }} aria-hidden="true" />}
                        <Button onClick={() => setAvatarFor(pos)}>Choose avatar</Button>
                      </SpaceBetween>
                    </FormField>
                  </ColumnLayout>
                  <FormField
                    label="Agent runtime ARN"
                    errorText={invalid ? 'Not a valid Bedrock AgentCore runtime ARN' : undefined}
                    secondaryControl={
                      <SpaceBetween direction="horizontal" size="xs">
                        <Button disabled={invalid || slotSaving[pos]} loading={slotSaving[pos]}
                          onClick={() => saveSlot(pos)}>Save</Button>
                        <Button disabled={!s.arn || invalid || fit?.busy}
                          loading={fit?.busy} onClick={() => runFitness(pos)}>Test</Button>
                      </SpaceBetween>
                    }
                  >
                    <Input
                      value={s.arn}
                      placeholder="arn:aws:bedrock-agentcore:us-east-1:…:runtime/…"
                      invalid={invalid}
                      onChange={({ detail: d }) => patchSlot(pos, { arn: d.value })}
                    />
                  </FormField>
                  <SpaceBetween direction="horizontal" size="xs">
                    <span aria-hidden="true" style={{ fontSize: 16 }} title={healthTitle(fit)}>
                      {healthHeart(fit)}
                    </span>
                    {fit?.result && (
                      <StatusIndicator type={fit.result.success ? 'success' : 'error'}>
                        {fit.result.success
                          ? `PASS — ${fit.result.runtimeStatus}, ${fit.result.responseTimeMs}ms`
                          : `FAIL — ${fit.result.runtimeStatus}`}
                      </StatusIndicator>
                    )}
                    {!fit?.result && !fit?.error && (
                      <Box color="text-body-secondary" fontSize="body-s">Not tested yet</Box>
                    )}
                    {fit?.error && <StatusIndicator type="error">{fit.error}</StatusIndicator>}
                  </SpaceBetween>
                  {s.arn && (
                    <ColumnLayout columns={3} variant="text-grid">
                      <div>
                        <Box variant="awsui-key-label">Invocations</Box>
                        <Box>{metricValue(metrics[pos]?.invocations)}</Box>
                      </div>
                      <div>
                        <Box variant="awsui-key-label">Tokens</Box>
                        <Box>{metricValue(metrics[pos]?.tokens)}</Box>
                      </div>
                      <div>
                        <Box variant="awsui-key-label">Avg latency</Box>
                        <Box>{metrics[pos]?.avgLatencyMs != null ? `${Math.round(metrics[pos]!.avgLatencyMs!)} ms` : 'n/a'}</Box>
                      </div>
                    </ColumnLayout>
                  )}
                </SpaceBetween>
              </Container>
            );
          })}
        </SpaceBetween>
      </Container>

      {/* Formation picker modal (P4) */}
      <FormationPickerModal
        visible={formationOpen}
        value={detail.formation}
        onDismiss={() => setFormationOpen(false)}
        onConfirm={(f) => { setDetail({ ...detail, formation: f }); setFormationOpen(false); }}
      />

      {/* Per-player avatar picker modal (P1) — character sprites, in this player's kit. */}
      <AvatarPickerModal
        visible={avatarFor !== null}
        title={avatarFor !== null ? `${POSITION_LABELS[avatarFor]} — choose avatar` : 'Choose avatar'}
        value={avatarFor !== null
          ? { character: slotDraft[avatarFor]?.character ?? null, skin_color: slotDraft[avatarFor]?.skin_color ?? null }
          : { character: null, skin_color: null }}
        primary={avatarFor !== null ? kitFor(avatarFor).primary : DEFAULT_KIT.primary}
        secondary={avatarFor !== null ? kitFor(avatarFor).secondary : DEFAULT_KIT.secondary}
        onDismiss={() => setAvatarFor(null)}
        onConfirm={(sel: AvatarSelection) => {
          if (avatarFor !== null) patchSlot(avatarFor, { character: sel.character, skin_color: sel.skin_color });
          setAvatarFor(null);
        }}
      />

      {/* Coach picker modal (P1) — real coach portraits, separate from players. */}
      <CoachPickerModal
        visible={coachOpen}
        value={detail.coach_appearance}
        onDismiss={() => setCoachOpen(false)}
        onConfirm={(c) => { setDetail({ ...detail, coach_appearance: c }); setCoachOpen(false); }}
      />
    </SpaceBetween>
  );
}

/** A label-free row of kit colour swatches with a small caption. */
function KitSwatches({ label, value, onChange }: { label: string; value: string; onChange: (c: string) => void }) {
  return (
    <SpaceBetween direction="horizontal" size="xs">
      <Box variant="awsui-key-label" fontSize="body-s">{label}</Box>
      {KIT_SWATCHES.map((c) => (
        <div
          key={c}
          role="button"
          tabIndex={0}
          aria-label={`${label} colour`}
          aria-pressed={c.toLowerCase() === value.toLowerCase()}
          onClick={() => onChange(c)}
          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onChange(c); } }}
          style={{
            width: 24, height: 24, borderRadius: '50%', cursor: 'pointer', background: c,
            border: c.toLowerCase() === value.toLowerCase() ? '3px solid #0972d3' : '2px solid rgba(255,255,255,0.3)',
          }}
        />
      ))}
    </SpaceBetween>
  );
}

function metricValue(v: number | null | undefined): string {
  // Recent AgentCore usage (last 24h). null/undefined => not available.
  if (v == null) return 'n/a';
  return v >= 1000 ? v.toLocaleString() : String(v);
}

/**
 * Red/amber/green player-health heart (Issue P5), driven by the last fitness
 * test: green = PASS, red = FAIL, amber = currently testing, grey = untested.
 */
type FitState = { busy?: boolean; result?: FitnessResult; error?: string } | undefined;
function healthHeart(fit: FitState): string {
  if (fit?.busy) return '🧡';                 // amber — testing
  if (fit?.result?.success) return '💚';      // green — healthy
  if (fit?.result || fit?.error) return '❤️'; // red — failed
  return '🤍';                                // untested
}
function healthTitle(fit: FitState): string {
  if (fit?.busy) return 'Testing…';
  if (fit?.result?.success) return 'Healthy — last test passed';
  if (fit?.result || fit?.error) return 'Unhealthy — last test failed';
  return 'Not tested yet';
}

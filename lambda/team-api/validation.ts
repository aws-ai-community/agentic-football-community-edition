/**
 * Task 5.2 — pure validation + shaping helpers for the team & agent API.
 *
 * Kept free of AWS SDK calls so they can be unit/property-tested offline. The
 * handler (index.ts) wires these to DynamoDB. Shapes follow Requirement 2.
 */

// Supported formations (Req 2.8); default new team = 1-2-1 (Req 2.8).
export const SUPPORTED_FORMATIONS = [
  '1-0-3', '1-1-2', '1-2-1', '2-0-2', '2-1-1', '3-0-1', '1-1-1-1', '4-0-0',
] as const;
export const DEFAULT_FORMATION = '1-2-1';

export const PLAYERS_PER_TEAM = 5;   // player ids 0..4, 0 = GK
export const GK_POSITION = 0;

// Position labels used for default agent slot names ("GK 1", "DEF 1", ...).
export const POSITION_LABELS: Record<number, string> = {
  0: 'GK', 1: 'DEF', 2: 'MID', 3: 'FWD1', 4: 'FWD2',
};

export type Formation = typeof SUPPORTED_FORMATIONS[number];

export interface TeamColors {
  primary: string;
  secondary: string;
}

/** The persisted / returned team object (Req 2.10 cosmetics + formation). */
export interface Team {
  team_id: string;
  owner_id: string;
  team_code: string;
  name: string;
  formation: string;
  coach_name: string | null;
  coach_appearance: string | null;
  kit_id: number | null;
  colors: TeamColors | null;
  gk_colors: TeamColors | null;
  icon_url: string | null;
  tournament_id: string | null;
  created_at: string;
  updated_at: string;
}

/** One agent slot record (GET /agents item). */
export interface Agent {
  id: string;
  teamId: string;
  name: string;
  position: number;             // 0..4
  agentArn: string | null;
  // Player appearance for the game renderer.
  character: string | null;     // preset id, e.g. "M_AsiaHair"
  skin_color: string | null;    // hex, e.g. "#6C381B"
  lastFitnessStatus: string | null;   // PASS | FAIL | null
  lastFitnessAt: string | null;
  lastFitnessError: string | null;
  lastFitnessArn: string | null;
  system_prompt: string | null;
  model_id: string | null;
  createdAt: string;
  updatedAt: string;
}

export function isSupportedFormation(f: unknown): f is Formation {
  return typeof f === 'string' && (SUPPORTED_FORMATIONS as readonly string[]).includes(f);
}

/**
 * Well-formed Bedrock AgentCore runtime ARN (Req 2.2), e.g.
 *   arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/my_agent-AbC123
 * Region is a normal AWS region token; account is 12 digits; the resource is a
 * runtime path. We do NOT check reachability here (that's the fitness test, 5.3).
 */
const AGENTCORE_ARN_RE =
  /^arn:aws[a-z-]*:bedrock-agentcore:[a-z]{2}-[a-z]+-\d{1}:\d{12}:runtime\/[A-Za-z0-9_.-]+$/;

export function isValidAgentCoreArn(arn: unknown): arn is string {
  return typeof arn === 'string' && AGENTCORE_ARN_RE.test(arn.trim());
}

/** True hex-ish color like #AABBCC or #ABC. */
function isColor(v: unknown): v is string {
  return typeof v === 'string' && /^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(v);
}

export function normaliseColors(c: unknown): TeamColors | null {
  if (c && typeof c === 'object') {
    const o = c as Record<string, unknown>;
    if (isColor(o.primary) && isColor(o.secondary)) {
      return { primary: o.primary as string, secondary: o.secondary as string };
    }
  }
  return null;
}

export interface TeamInput {
  name?: unknown;
  formation?: unknown;
  coach_name?: unknown;
  coach_appearance?: unknown;
  kit_id?: unknown;
  colors?: unknown;
  gk_colors?: unknown;
  icon_url?: unknown;
}

export interface ValidationResult<T> {
  ok: boolean;
  value?: T;
  error?: string;
}

/**
 * Validate + normalise a create/edit team payload. Formation defaults to 1-2-1
 * on create; an out-of-set formation is rejected (Req 2.9). Cosmetics are
 * optional and coerced to the stored shape (Req 2.10).
 */
export function validateTeamInput(
  body: TeamInput,
  { isCreate }: { isCreate: boolean },
): ValidationResult<Partial<Team>> {
  const out: Partial<Team> = {};

  if (body.name !== undefined) {
    if (typeof body.name !== 'string' || body.name.trim().length === 0 || body.name.trim().length > 50) {
      return { ok: false, error: 'name must be 1–50 characters' };
    }
    out.name = body.name.trim();
  } else if (isCreate) {
    return { ok: false, error: 'name is required' };
  }

  if (body.formation !== undefined) {
    if (!isSupportedFormation(body.formation)) {
      return { ok: false, error: `formation must be one of ${SUPPORTED_FORMATIONS.join(', ')}` };
    }
    out.formation = body.formation;
  } else if (isCreate) {
    out.formation = DEFAULT_FORMATION;    // Req 2.8 default
  }

  if (body.coach_name !== undefined) {
    out.coach_name = body.coach_name === null ? null : String(body.coach_name).slice(0, 50);
  }
  if (body.coach_appearance !== undefined) {
    out.coach_appearance = body.coach_appearance === null ? null : String(body.coach_appearance).slice(0, 64);
  }
  if (body.kit_id !== undefined) {
    if (body.kit_id !== null && !Number.isInteger(body.kit_id)) {
      return { ok: false, error: 'kit_id must be an integer' };
    }
    out.kit_id = body.kit_id as number | null;
  }
  if (body.colors !== undefined) {
    const c = normaliseColors(body.colors);
    if (body.colors !== null && c === null) {
      return { ok: false, error: 'colors must be {primary,secondary} hex values' };
    }
    out.colors = c;
  }
  if (body.gk_colors !== undefined) {
    const c = normaliseColors(body.gk_colors);
    if (body.gk_colors !== null && c === null) {
      return { ok: false, error: 'gk_colors must be {primary,secondary} hex values' };
    }
    out.gk_colors = c;
  }
  if (body.icon_url !== undefined) {
    out.icon_url = body.icon_url === null ? null : String(body.icon_url).slice(0, 2048);
  }

  return { ok: true, value: out };
}

/** Validate a single agent-slot update (position + ARN). */
export function validateAgentSlot(
  position: unknown,
  agentArn: unknown,
): ValidationResult<{ position: number; agentArn: string | null }> {
  if (!Number.isInteger(position) || (position as number) < 0 || (position as number) > 4) {
    return { ok: false, error: 'position must be an integer 0–4' };
  }
  // A slot may be cleared (null/empty) or set to a valid ARN.
  if (agentArn === null || agentArn === undefined || agentArn === '') {
    return { ok: true, value: { position: position as number, agentArn: null } };
  }
  if (!isValidAgentCoreArn(agentArn)) {
    return { ok: false, error: 'agentArn must be a well-formed Bedrock AgentCore runtime ARN' };
  }
  return { ok: true, value: { position: position as number, agentArn: (agentArn as string).trim() } };
}

/**
 * Player (agent) appearance, the PUT /agents/{id} body
 * a preset `character` id like
 * `M_AsiaHair` / `F_AfricaHair` (gender prefix + hairstyle) and a `skin_color`
 * hex. `name` is the player's display name shown in-match. All optional so an
 * appearance-only edit doesn't need to resend the others.
 */
const CHARACTER_RE = /^[MF]_[A-Za-z]{1,32}$/;

export interface AgentAppearanceInput {
  name?: unknown;
  character?: unknown;
  skin_color?: unknown;
}

export function validateAgentAppearance(
  body: AgentAppearanceInput,
): ValidationResult<{ name?: string; character?: string | null; skin_color?: string | null }> {
  const out: { name?: string; character?: string | null; skin_color?: string | null } = {};

  if (body.name !== undefined) {
    if (typeof body.name !== 'string' || body.name.trim().length === 0 || body.name.trim().length > 32) {
      return { ok: false, error: 'name must be 1–32 characters' };
    }
    out.name = body.name.trim();
  }
  if (body.character !== undefined) {
    if (body.character === null || body.character === '') {
      out.character = null;
    } else if (typeof body.character !== 'string' || !CHARACTER_RE.test(body.character)) {
      return { ok: false, error: 'character must be a preset id like M_AsiaHair or F_BrownHair' };
    } else {
      out.character = body.character;
    }
  }
  if (body.skin_color !== undefined) {
    if (body.skin_color === null || body.skin_color === '') {
      out.skin_color = null;
    } else if (!isColor(body.skin_color)) {
      return { ok: false, error: 'skin_color must be a hex colour like #6C381B' };
    } else {
      out.skin_color = body.skin_color as string;
    }
  }
  return { ok: true, value: out };
}

/**
 * Readiness (Req 2.4): a team is playable only when all 5 slots hold a valid
 * ARN. Returns which player ids are missing/invalid so the UI can flag them.
 */
export function teamReadiness(agents: Pick<Agent, 'position' | 'agentArn'>[]): {
  playable: boolean;
  missing: number[];
  invalid: number[];
} {
  const byPos = new Map<number, string | null>();
  for (const a of agents) byPos.set(a.position, a.agentArn ?? null);
  const missing: number[] = [];
  const invalid: number[] = [];
  for (let pos = 0; pos < PLAYERS_PER_TEAM; pos++) {
    const arn = byPos.get(pos);
    if (arn === undefined || arn === null || arn === '') {
      missing.push(pos);
    } else if (!isValidAgentCoreArn(arn)) {
      invalid.push(pos);
    }
  }
  return { playable: missing.length === 0 && invalid.length === 0, missing, invalid };
}

/** Default agent slot name, e.g. "GK 1", "DEF 1". */
export function defaultAgentName(position: number): string {
  return `${POSITION_LABELS[position] ?? `P${position}`} 1`;
}

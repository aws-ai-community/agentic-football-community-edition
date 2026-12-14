/**
 * Task 5.2 contract tests — team & agent validation/shaping vs the API contract
 * and Requirement 2. Run: npx vitest run tests/team-api
 */
import { describe, it, expect } from 'vitest';
import fc from 'fast-check';
import {
  SUPPORTED_FORMATIONS, DEFAULT_FORMATION,
  isSupportedFormation, isValidAgentCoreArn, validateTeamInput,
  validateAgentSlot, validateAgentAppearance, teamReadiness, normaliseColors, defaultAgentName,
} from '../../lambda/team-api/validation';

const VALID_ARN = 'arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/example-runtime';

describe('formation validation (Req 2.8/2.9)', () => {
  it('accepts every supported formation', () => {
    for (const f of SUPPORTED_FORMATIONS) expect(isSupportedFormation(f)).toBe(true);
  });
  it('rejects unsupported formations', () => {
    for (const f of ['9-9-9', '1-2-2', '', '4-4-2', null, 5]) {
      expect(isSupportedFormation(f)).toBe(false);
    }
  });
  it('defaults a new team to 1-2-1', () => {
    const v = validateTeamInput({ name: 'My Team' }, { isCreate: true });
    expect(v.ok).toBe(true);
    expect(v.value?.formation).toBe(DEFAULT_FORMATION);
    expect(DEFAULT_FORMATION).toBe('1-2-1');
  });
  it('rejects an out-of-set formation on create', () => {
    const v = validateTeamInput({ name: 'X', formation: '4-4-2' }, { isCreate: true });
    expect(v.ok).toBe(false);
  });
});

describe('ARN validation (Req 2.2)', () => {
  it('accepts the live-shaped AgentCore runtime ARN', () => {
    expect(isValidAgentCoreArn(VALID_ARN)).toBe(true);
  });
  it('rejects malformed ARNs', () => {
    for (const bad of [
      '', 'not-an-arn',
      'arn:aws:lambda:us-east-1:123456789012:function/foo',
      'arn:aws:bedrock-agentcore:us-east-1:123456789012:agent/foo',
      'arn:aws:bedrock-agentcore::123456789012:runtime/foo',       // no region
      'arn:aws:bedrock-agentcore:us-east-1:12345:runtime/foo',     // short account
      null, 42,
    ]) {
      expect(isValidAgentCoreArn(bad)).toBe(false);
    }
  });
  it('property: only the exact ARN grammar validates', () => {
    fc.assert(fc.property(
      fc.record({
        region: fc.constantFrom('us-east-1', 'eu-west-2', 'ap-southeast-1'),
        acct: fc.stringMatching(/^[0-9]{12}$/),
        name: fc.stringMatching(/^[A-Za-z0-9_.-]{1,40}$/),
      }),
      ({ region, acct, name }) => {
        const arn = `arn:aws:bedrock-agentcore:${region}:${acct}:runtime/${name}`;
        expect(isValidAgentCoreArn(arn)).toBe(true);
      },
    ));
  });
});

describe('name validation (Req 2.3)', () => {
  it('requires a non-empty name on create', () => {
    expect(validateTeamInput({}, { isCreate: true }).ok).toBe(false);
    expect(validateTeamInput({ name: '   ' }, { isCreate: true }).ok).toBe(false);
    expect(validateTeamInput({ name: 'a'.repeat(51) }, { isCreate: true }).ok).toBe(false);
  });
  it('allows editing name without formation (edit mode)', () => {
    const v = validateTeamInput({ name: 'Renamed' }, { isCreate: false });
    expect(v.ok).toBe(true);
    expect(v.value?.name).toBe('Renamed');
    expect(v.value?.formation).toBeUndefined();
  });
});

describe('cosmetics (Req 2.10)', () => {
  it('accepts valid colors', () => {
    expect(normaliseColors({ primary: '#ECECEC', secondary: '#12ACEC' }))
      .toEqual({ primary: '#ECECEC', secondary: '#12ACEC' });
    expect(normaliseColors({ primary: '#abc', secondary: '#DEF' }))
      .toEqual({ primary: '#abc', secondary: '#DEF' });
  });
  it('rejects invalid colors', () => {
    expect(normaliseColors({ primary: 'red', secondary: '#12ACEC' })).toBeNull();
    expect(normaliseColors({ primary: '#ECECEC' })).toBeNull();
    expect(normaliseColors(null)).toBeNull();
  });
  it('validates the full cosmetic set', () => {
    const v = validateTeamInput({
      name: 'Cosmetic FC',
      coach_name: 'Coach A', coach_appearance: 'Male_Yellow', kit_id: 2,
      colors: { primary: '#ECECEC', secondary: '#12ACEC' },
      gk_colors: { primary: '#9B59B6', secondary: '#9B59B6' },
      icon_url: 'https://example.com/logo.png',
    }, { isCreate: true });
    expect(v.ok).toBe(true);
    expect(v.value?.coach_name).toBe('Coach A');
    expect(v.value?.kit_id).toBe(2);
    expect(v.value?.gk_colors).toEqual({ primary: '#9B59B6', secondary: '#9B59B6' });
  });
  it('rejects a non-integer kit_id', () => {
    expect(validateTeamInput({ name: 'X', kit_id: 1.5 }, { isCreate: true }).ok).toBe(false);
  });
});

describe('agent slot validation (Req 2.2/2.3)', () => {
  it('accepts a valid ARN at a valid position', () => {
    const v = validateAgentSlot(0, VALID_ARN);
    expect(v.ok).toBe(true);
    expect(v.value).toEqual({ position: 0, agentArn: VALID_ARN });
  });
  it('allows clearing a slot (null/empty)', () => {
    expect(validateAgentSlot(2, null).value?.agentArn).toBeNull();
    expect(validateAgentSlot(2, '').value?.agentArn).toBeNull();
  });
  it('rejects out-of-range positions', () => {
    expect(validateAgentSlot(5, VALID_ARN).ok).toBe(false);
    expect(validateAgentSlot(-1, VALID_ARN).ok).toBe(false);
  });
  it('rejects a malformed ARN', () => {
    expect(validateAgentSlot(1, 'nope').ok).toBe(false);
  });
});

describe('agent appearance (player name + character + skin_color)', () => {
  it('accepts a valid name, character preset, and skin hex', () => {
    const v = validateAgentAppearance({ name: 'Dbro', character: 'F_AfricaHair', skin_color: '#6C381B' });
    expect(v.ok).toBe(true);
    expect(v.value).toEqual({ name: 'Dbro', character: 'F_AfricaHair', skin_color: '#6C381B' });
  });
  it('allows a partial (appearance-only) edit', () => {
    const v = validateAgentAppearance({ character: 'M_AsiaHair' });
    expect(v.ok).toBe(true);
    expect(v.value).toEqual({ character: 'M_AsiaHair' });
  });
  it('allows clearing character/skin (null)', () => {
    const v = validateAgentAppearance({ character: null, skin_color: '' });
    expect(v.ok).toBe(true);
    expect(v.value).toEqual({ character: null, skin_color: null });
  });
  it('rejects a bad character preset', () => {
    expect(validateAgentAppearance({ character: 'dragon' }).ok).toBe(false);
    expect(validateAgentAppearance({ character: 'X_Hair' }).ok).toBe(false);
  });
  it('rejects a non-hex skin_color', () => {
    expect(validateAgentAppearance({ skin_color: 'brown' }).ok).toBe(false);
  });
  it('rejects an empty or over-long name', () => {
    expect(validateAgentAppearance({ name: '' }).ok).toBe(false);
    expect(validateAgentAppearance({ name: 'x'.repeat(33) }).ok).toBe(false);
  });
});

describe('team readiness (Req 2.4)', () => {
  const fullSquad = [0, 1, 2, 3, 4].map((position) => ({ position, agentArn: VALID_ARN }));
  it('is playable only when all 5 slots hold valid ARNs', () => {
    const r = teamReadiness(fullSquad);
    expect(r.playable).toBe(true);
    expect(r.missing).toEqual([]);
    expect(r.invalid).toEqual([]);
  });
  it('flags missing slots', () => {
    const r = teamReadiness([
      { position: 0, agentArn: VALID_ARN },
      { position: 1, agentArn: null },
      { position: 2, agentArn: VALID_ARN },
    ]);
    expect(r.playable).toBe(false);
    expect(r.missing).toContain(1);
    expect(r.missing).toContain(3);
    expect(r.missing).toContain(4);
  });
  it('flags invalid ARNs separately from missing', () => {
    const squad = fullSquad.map((s, i) => (i === 2 ? { position: 2, agentArn: 'bad-arn' } : s));
    const r = teamReadiness(squad);
    expect(r.playable).toBe(false);
    expect(r.invalid).toEqual([2]);
    expect(r.missing).toEqual([]);
  });
});

describe('default agent slot names', () => {
  it('names slots by position', () => {
    expect(defaultAgentName(0)).toBe('GK 1');
    expect(defaultAgentName(1)).toBe('DEF 1');
    expect(defaultAgentName(4)).toBe('FWD2 1');
  });
});

/**
 * Task 10.1 tests — tournament lifecycle state machine + codes/slug (pure).
 * Run: npx vitest run tests/league
 */
import { describe, it, expect } from 'vitest';
import {
  TOURNAMENT_STATES, isValidTransition, registrationOpen, loginRefused,
  genEventCode, genPublicSlug, publicLink, validateTournamentInput,
} from '../../lambda/admin-api/tournament';

describe('lifecycle transitions (Req 9.1.4)', () => {
  it('allows the forward chain', () => {
    expect(isValidTransition('draft', 'registration')).toBe(true);
    expect(isValidTransition('registration', 'in_progress')).toBe(true);
    expect(isValidTransition('in_progress', 'completed')).toBe(true);
    expect(isValidTransition('completed', 'archived')).toBe(true);
  });
  it('allows archiving early from live states', () => {
    expect(isValidTransition('draft', 'archived')).toBe(true);
    expect(isValidTransition('registration', 'archived')).toBe(true);
    expect(isValidTransition('in_progress', 'archived')).toBe(true);
  });
  it('rejects backward + skip + terminal moves', () => {
    expect(isValidTransition('in_progress', 'registration')).toBe(false);
    expect(isValidTransition('draft', 'in_progress')).toBe(false);      // skip
    expect(isValidTransition('completed', 'in_progress')).toBe(false);
    expect(isValidTransition('archived', 'registration')).toBe(false);  // terminal
  });
  it('rejects unknown states', () => {
    expect(isValidTransition('registration', 'bogus' as any)).toBe(false);
  });
});

describe('registration + login gating', () => {
  it('registration is open only in the registration state', () => {
    expect(registrationOpen('registration')).toBe(true);
    for (const s of ['draft', 'in_progress', 'completed', 'archived']) {
      expect(registrationOpen(s)).toBe(false);
    }
  });
  it('login is refused only when archived (Req 9.1.4)', () => {
    expect(loginRefused('archived')).toBe(true);
    for (const s of ['registration', 'in_progress', 'completed']) {
      expect(loginRefused(s)).toBe(false);
    }
  });
});

describe('codes + public link', () => {
  it('event codes are 8 unambiguous chars', () => {
    const c = genEventCode();
    expect(c).toMatch(/^[ABCDEFGHJKLMNPQRSTUVWXYZ23456789]{8}$/);
  });
  it('public slug + link', () => {
    const slug = genPublicSlug();
    expect(slug.length).toBe(16);
    // Relative when no base URL is provided.
    expect(publicLink(slug)).toEqual({ slug, url: `/e/${slug}/` });
    // Absolute + shareable when the site origin is provided (trailing slash trimmed).
    expect(publicLink(slug, 'https://d123.cloudfront.net')).toEqual({
      slug, url: `https://d123.cloudfront.net/e/${slug}/`,
    });
    expect(publicLink(slug, 'https://d123.cloudfront.net/').url).toBe(`https://d123.cloudfront.net/e/${slug}/`);
  });
  it('codes are effectively unique across calls', () => {
    const set = new Set(Array.from({ length: 200 }, () => genEventCode()));
    expect(set.size).toBeGreaterThan(190);
  });
});

describe('validateTournamentInput', () => {
  it('requires a name + sensible bounds', () => {
    expect(validateTournamentInput({} as any).ok).toBe(false);
    expect(validateTournamentInput({ name: 'X', max_teams: 1 }).ok).toBe(false);
    expect(validateTournamentInput({ name: 'X', min_players_per_team: 0 }).ok).toBe(false);
  });
  it('defaults game_id=soccer + open_play + max_teams', () => {
    const v = validateTournamentInput({ name: 'AFC' });
    expect(v.ok).toBe(true);
    expect(v.value.game_id).toBe('soccer');
    expect(v.value.format).toBe('open_play');
    expect(v.value.max_teams).toBe(80);
  });
  it('all states enumerated', () => {
    expect(TOURNAMENT_STATES).toContain('registration');
    expect(TOURNAMENT_STATES).toContain('archived');
  });
});

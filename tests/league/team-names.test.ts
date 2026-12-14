/**
 * A2 — friendly bulk team-name generator. Run: npx vitest run tests/league/team-names.test.ts
 */
import { describe, it, expect } from 'vitest';
import { generateTeamNames, FIRST_WORDS, SECOND_WORDS } from '../../lambda/admin-api/team-names';

describe('generateTeamNames (A2)', () => {
  it('returns the requested count of distinct names', () => {
    const names = generateTeamNames(10);
    expect(names).toHaveLength(10);
    expect(new Set(names.map((n) => n.toLowerCase())).size).toBe(10);
  });

  it('each name is "<First> <Second>" from the pools', () => {
    const names = generateTeamNames(6);
    for (const n of names) {
      const [first, ...rest] = n.split(' ');
      expect(FIRST_WORDS).toContain(first as any);
      // second word may carry a numeric suffix only when pools are exhausted;
      // for a small count it should be a clean pool noun.
      expect(SECOND_WORDS).toContain(rest.join(' ') as any);
    }
  });

  it('avoids names already used (case-insensitive)', () => {
    const used = ['Atlas Crocodiles', 'copper serpents'];
    const names = generateTeamNames(8, used);
    const lower = names.map((n) => n.toLowerCase());
    expect(lower).not.toContain('atlas crocodiles');
    expect(lower).not.toContain('copper serpents');
  });

  it('still returns enough names when count exceeds the base pool combos is impossible — caps gracefully', () => {
    // Deterministic RNG so the test is stable.
    let seed = 1;
    const rng = () => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x7fffffff; };
    const names = generateTeamNames(60, [], rng);
    expect(names).toHaveLength(60);
    expect(new Set(names.map((n) => n.toLowerCase())).size).toBe(60);
  });
});

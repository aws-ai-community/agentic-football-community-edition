/**
 * Issue A2 — friendly default team-name generator for bulk team-code minting.
 *
 * Combines an adjective/first-word pool (AWS-flavoured, e.g. Atlas, Copper,
 * Granite) with a noun pool (animals + other nouns, e.g. Crocodiles, Knights,
 * Neutrons) to produce names like "Atlas Crocodiles". Pure + deterministic
 * given an injected RNG, so it's unit-testable. The caller passes the set of
 * names already used in the league/tournament so we never collide.
 */

// First word — evocative adjectives/nouns (the AWS instance-name flavour).
export const FIRST_WORDS = [
  'Atlas', 'Copper', 'Granite', 'Crafty', 'Dapper', 'Claw', 'Gorge', 'Dusk',
  'Amber', 'Basalt', 'Cobalt', 'Cedar', 'Delta', 'Ember', 'Flint', 'Frost',
  'Harbor', 'Ivory', 'Jade', 'Keel', 'Lumen', 'Marble', 'Nimbus', 'Onyx',
  'Pike', 'Quartz', 'Ridge', 'Slate', 'Tundra', 'Umber', 'Vortex', 'Willow',
] as const;

// Second word — animals + other characterful nouns.
export const SECOND_WORDS = [
  'Crocodiles', 'Serpents', 'Leopards', 'Knights', 'Neutrons', 'Trawlers',
  'Falcons', 'Badgers', 'Mariners', 'Rangers', 'Comets', 'Vipers', 'Otters',
  'Griffins', 'Jackals', 'Wolves', 'Hornets', 'Lynxes', 'Titans', 'Pumas',
  'Ravens', 'Stags', 'Sharks', 'Foxes', 'Bisons', 'Cobras', 'Herons', 'Owls',
] as const;

export type Rng = () => number;

function pick<T>(arr: readonly T[], rng: Rng): T {
  return arr[Math.floor(rng() * arr.length) % arr.length];
}

/**
 * Generate `count` distinct friendly names, avoiding any in `used` (compared
 * case-insensitively). Falls back to a numeric suffix if the pools are
 * exhausted, so it always returns `count` names.
 */
export function generateTeamNames(
  count: number,
  used: Iterable<string> = [],
  rng: Rng = Math.random,
): string[] {
  const taken = new Set<string>();
  for (const u of used) taken.add(u.trim().toLowerCase());

  const out: string[] = [];
  const maxAttempts = count * 50 + 100;
  let attempts = 0;

  while (out.length < count && attempts < maxAttempts) {
    attempts++;
    const name = `${pick(FIRST_WORDS, rng)} ${pick(SECOND_WORDS, rng)}`;
    if (!taken.has(name.toLowerCase())) {
      taken.add(name.toLowerCase());
      out.push(name);
    }
  }

  // Pools exhausted (very large count): append numbered fallbacks.
  let n = 2;
  while (out.length < count) {
    const base = `${pick(FIRST_WORDS, rng)} ${pick(SECOND_WORDS, rng)}`;
    const name = `${base} ${n++}`;
    if (!taken.has(name.toLowerCase())) {
      taken.add(name.toLowerCase());
      out.push(name);
    }
  }
  return out;
}

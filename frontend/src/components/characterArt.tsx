/**
 * Character portraits (Issue P1).
 *
 * For the portal's avatar picker we render an SVG portrait per character
 * (hair style + an appropriate skin tone).
 *
 * CRITICAL (sensitivity): these are the 5 pre-made characters the game ships
 * (character_f_africahair, _f_brownhair, _f_redhair, _m_asiahair, _m_blondhair).
 * Each is a complete, appropriate avatar — the player picks ONE, they do NOT mix
 * a hairstyle with an arbitrary skin tone. That's what prevents nonsensical /
 * offensive combinations (e.g. an African character with blond hair).
 */

export interface CharacterArt {
  skin: string;
  hair: string;
  /** How the hair is drawn. */
  style: 'afro' | 'short' | 'long' | 'bob';
}

// Visual spec per character id. Skin tones are matched to the
// asset's intended look; hair colour/style matches the asset name.
const ART: Record<string, CharacterArt> = {
  F_AfricaHair: { skin: '#6B4423', hair: '#1C1109', style: 'afro' },
  F_BrownHair: { skin: '#E7B98F', hair: '#5A3A22', style: 'long' },
  F_RedHair: { skin: '#F1C9A5', hair: '#A33E1F', style: 'bob' },
  M_AsiaHair: { skin: '#E8C19B', hair: '#15110D', style: 'short' },
  M_BlondHair: { skin: '#F1C9A5', hair: '#D9B45B', style: 'short' },
};

export function hasCharacterArt(id: string | null | undefined): boolean {
  return !!id && id in ART;
}

/** An inline SVG portrait for a real character id. Falls back to a neutral head. */
export function CharacterPortrait({ id, size = 64 }: { id: string | null; size?: number }) {
  const art = (id && ART[id]) || { skin: '#C9A27A', hair: '#3A2A1A', style: 'short' as const };
  const r = size;
  return (
    <svg width={r} height={r} viewBox="0 0 64 64" role="img" aria-label={id || 'character'}
      style={{ display: 'block', borderRadius: '50%', background: 'rgba(255,255,255,0.06)' }}>
      {/* shoulders */}
      <path d="M12 64 C12 50 20 46 32 46 C44 46 52 50 52 64 Z" fill="#2b5fa0" />
      {/* neck */}
      <rect x="27" y="38" width="10" height="10" rx="3" fill={art.skin} />
      {/* head */}
      <circle cx="32" cy="28" r="14" fill={art.skin} />
      {/* hair by style */}
      {art.style === 'afro' && (
        <>
          <circle cx="32" cy="20" r="16" fill={art.hair} />
          <circle cx="32" cy="27" r="14" fill={art.skin} />
          <path d="M18 27 A14 14 0 0 1 46 27 L46 20 A16 16 0 0 0 18 20 Z" fill={art.hair} />
        </>
      )}
      {art.style === 'short' && (
        <path d="M18 26 C18 15 46 15 46 26 L46 20 C46 12 18 12 18 20 Z" fill={art.hair} />
      )}
      {art.style === 'long' && (
        <>
          <path d="M17 40 C15 24 20 12 32 12 C44 12 49 24 47 40 L41 40 C43 26 40 18 32 18 C24 18 21 26 23 40 Z" fill={art.hair} />
          <path d="M18 24 C18 14 46 14 46 24 L46 19 C46 12 18 12 18 19 Z" fill={art.hair} />
        </>
      )}
      {art.style === 'bob' && (
        <path d="M18 34 C16 20 22 12 32 12 C42 12 48 20 46 34 L40 34 C42 22 38 18 32 18 C26 18 22 22 24 34 Z" fill={art.hair} />
      )}
      {/* eyes */}
      <circle cx="27" cy="28" r="1.6" fill="#1b1b1b" />
      <circle cx="37" cy="28" r="1.6" fill="#1b1b1b" />
      {/* smile */}
      <path d="M27 33 Q32 37 37 33" stroke="#8a5a3b" strokeWidth="1.5" fill="none" strokeLinecap="round" />
    </svg>
  );
}

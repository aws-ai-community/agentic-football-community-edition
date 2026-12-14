/**
 * Task 10A.0 — Agentic Football visual-identity design tokens.
 *
 * These are OUR tokens, colours, fonts, radii, spacing. We reproduce the retro/arcade look in our own components; we do NOT
 * import the upstream app, its MUI theme object, or any of its code. Fonts are
 * open-licensed Google Fonts (Press Start 2P + Noto Sans, OFL) which we
 * self-host, so the app stands alone.
 *
 * Palette: bg #0d0d0d, body #ffffff, heading cyan #00ffff,
 * action neon-green rgb(0,255,0) on rgba(0,255,0,0.15), button radius 4px,
 * button padding 8px/16px, display font "Press Start 2P".
 */

export const afColors = {
  background: '#0d0d0d',
  surface: '#161616',
  text: '#ffffff',
  textSecondary: '#b8b8b8',
  heading: '#00ffff',        // cyan
  accent: '#00ff00',         // neon green
  accentSoft: 'rgba(0, 255, 0, 0.15)',
  accentBorder: 'rgba(0, 255, 0, 0.5)',
  danger: '#ff3b3b',
  home: '#12acec',           // HOME team accent
  away: '#ec4b12',           // AWAY team accent
} as const;

export const afFonts = {
  // display / arcade headings + buttons
  display: '"Press Start 2P", "Noto Sans JP", "Noto Sans KR", "Noto Sans Thai", "Noto Sans", monospace',
  // body copy
  body: '"Noto Sans", system-ui, sans-serif',
} as const;

export const afType = {
  h1: { size: '18px', lineHeight: '28.8px', weight: 700 },
  h2: { size: '14px', lineHeight: '22px', weight: 700 },
  body: { size: '12px', lineHeight: '19.2px', weight: 400 },
  button: { size: '10px', weight: 400 },
} as const;

export const afSpacing = {
  buttonPadding: '8px 16px',
  radius: '4px',
} as const;

/** Google Fonts stylesheet href (self-host in production; CDN acceptable in dev). */
export const AF_FONTS_HREF =
  'https://fonts.googleapis.com/css2?family=Press+Start+2P&family=Noto+Sans:wght@400;700&display=swap';

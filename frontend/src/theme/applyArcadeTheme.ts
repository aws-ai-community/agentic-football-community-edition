/**
 * Task 10A (Option A) — apply the arcade visual identity at app boot.
 *
 * Injects the open-licensed Google Fonts (Press Start 2P + Noto Sans) and the
 * arcade CSS token overrides over the CloudScape shell. Idempotent. In
 * production the fonts should be self-hosted (vendored) so the app has no
 * runtime dependency on Google; the CDN href is fine for dev.
 */

import './arcade.css';
import { AF_FONTS_HREF } from './afTokens';

export function applyArcadeTheme(doc: Document = document): void {
  if (doc.getElementById('af-fonts')) return;   // idempotent
  // preconnect for faster font load
  const pre = doc.createElement('link');
  pre.rel = 'preconnect';
  pre.href = 'https://fonts.gstatic.com';
  pre.crossOrigin = 'anonymous';
  doc.head.appendChild(pre);

  const link = doc.createElement('link');
  link.id = 'af-fonts';
  link.rel = 'stylesheet';
  link.href = AF_FONTS_HREF;
  doc.head.appendChild(link);
}

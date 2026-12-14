import { useEffect, useRef } from 'react';

/**
 * Real in-game avatar preview (Issue P1).
 *
 * The game's player art is a two-layer sprite: a grayscale DIFFUSE (shading +
 * outlines) and an RGB MASK that marks regions — Red = skin, Green = primary
 * kit, Blue = secondary kit, black = hair/detail. The engine tints each region
 * then multiplies by the diffuse. We reproduce that exact compositing on a
 * <canvas> so the portal preview matches what appears in a match, including the
 * player's own team kit colours. The avatar images are provisioned at deploy
 * time and served from /avatars/<Character>.diffuse|mask.png.
 */

export interface RealAvatarProps {
  character: string;                 // e.g. 'F_AfricaHair'
  skin: string;                      // hex, e.g. '#6C381B'
  primary?: string;                  // team shirt colour (mask green)
  secondary?: string;                // team shorts colour (mask blue)
  hair?: string;                     // hair/detail colour (mask black)
  size?: number;                     // rendered px (sprite is upscaled, crisp)
}

function hexToRgb(hex: string): [number, number, number] {
  const h = hex.replace('#', '');
  const v = h.length === 3 ? h.split('').map((c) => c + c).join('') : h;
  const n = parseInt(v, 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = reject;
    img.src = src;
  });
}

export function RealAvatar({
  character, skin, primary = '#ECECEC', secondary = '#12ACEC', hair = '#1C1109', size = 72,
}: RealAvatarProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const canvas = canvasRef.current;
      if (!canvas) return;
      try {
        const [dImg, mImg] = await Promise.all([
          loadImage(`/avatars/${character}.diffuse.png`),
          loadImage(`/avatars/${character}.mask.png`),
        ]);
        if (cancelled) return;
        const w = dImg.width, h = dImg.height;
        // Offscreen read of both layers at native resolution.
        const off = document.createElement('canvas');
        off.width = w; off.height = h;
        const octx = off.getContext('2d')!;
        octx.drawImage(dImg, 0, 0);
        const diffuse = octx.getImageData(0, 0, w, h);
        octx.clearRect(0, 0, w, h);
        octx.drawImage(mImg, 0, 0);
        const mask = octx.getImageData(0, 0, w, h);

        const sk = hexToRgb(skin), pr = hexToRgb(primary), se = hexToRgb(secondary), ha = hexToRgb(hair);
        const out = octx.createImageData(w, h);
        const d = diffuse.data, m = mask.data, o = out.data;
        for (let i = 0; i < d.length; i += 4) {
          const da = d[i + 3];
          if (da < 10) { o[i + 3] = 0; continue; }
          const mr = m[i], mg = m[i + 1], mb = m[i + 2];
          let base = ha;                       // black mask → hair/detail
          if (mr > 120 && mr >= mg && mr >= mb) base = sk;
          else if (mg > 120 && mg >= mr && mg >= mb) base = pr;
          else if (mb > 120 && mb >= mr && mb >= mg) base = se;
          const shade = d[i] / 255;            // diffuse luminance (multiply)
          o[i] = base[0] * shade;
          o[i + 1] = base[1] * shade;
          o[i + 2] = base[2] * shade;
          o[i + 3] = da;
        }
        off.getContext('2d')!.putImageData(out, 0, 0);

        // Upscale crisply (nearest-neighbour) onto the visible canvas.
        canvas.width = size; canvas.height = size;
        const ctx = canvas.getContext('2d')!;
        ctx.clearRect(0, 0, size, size);
        ctx.imageSmoothingEnabled = false;
        // Fit the sprite centred with a little padding.
        const scale = Math.min(size / w, size / h) * 0.92;
        const dw = w * scale, dh = h * scale;
        ctx.drawImage(off, (size - dw) / 2, (size - dh) / 2, dw, dh);
      } catch {
        // Asset missing/broken — leave the canvas blank (caller shows a label).
      }
    })();
    return () => { cancelled = true; };
  }, [character, skin, primary, secondary, hair, size]);

  return (
    <canvas
      ref={canvasRef}
      width={size}
      height={size}
      aria-label={character}
      style={{ width: size, height: size, imageRendering: 'pixelated', borderRadius: 8, background: 'rgba(255,255,255,0.06)' }}
    />
  );
}

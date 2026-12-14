/**
 * The avatar images are provisioned at deploy time: either the real extracted
 * images or generic placeholders with the same names, sizes and formats.
 * These tests drive RealAvatar and CoachPickerModal with both kinds.
 */
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { RealAvatar } from '../../frontend/src/components/RealAvatar';
import { CoachPickerModal } from '../../frontend/src/components/CoachPickerModal';
import { COACH_APPEARANCE_OPTIONS } from '../../frontend/src/services/afApi';

type Px = [number, number, number, number];

/** 2x1 image: left pixel and right pixel. */
function pixels(left: Px, right: Px): Uint8ClampedArray {
  return Uint8ClampedArray.from([...left, ...right]);
}

// Placeholder-style: right pixel is outside the silhouette (alpha 0); mask red = skin, green = shirt.
const PLACEHOLDER = {
  diffuse: pixels([200, 200, 200, 255], [0, 0, 0, 0]),
  mask: pixels([255, 0, 0, 255], [0, 0, 0, 255]),
};
// Real-style: both pixels opaque; left is skin (red), right is the shirt (green); darker shading.
const REAL = {
  diffuse: pixels([128, 128, 128, 255], [255, 255, 255, 255]),
  mask: pixels([255, 0, 0, 255], [0, 255, 0, 255]),
};

let served: Record<string, Uint8ClampedArray | 'missing'>;
let written: Uint8ClampedArray | null;

class FakeImage {
  width = 2;
  height = 1;
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  pixels: Uint8ClampedArray | null = null;
  set src(url: string) {
    const entry = served[url];
    queueMicrotask(() => {
      if (!entry || entry === 'missing') { this.onerror?.(); return; }
      this.pixels = entry;
      this.onload?.();
    });
  }
}

beforeEach(() => {
  written = null;
  vi.stubGlobal('Image', FakeImage);
  let current: FakeImage | null = null;
  const ctx = {
    imageSmoothingEnabled: true,
    clearRect: vi.fn(),
    drawImage: vi.fn((img: unknown) => { if (img instanceof FakeImage) current = img; }),
    getImageData: vi.fn(() => ({ data: Uint8ClampedArray.from(current!.pixels!), width: 2, height: 1 })),
    createImageData: vi.fn((w: number, h: number) => ({ data: new Uint8ClampedArray(w * h * 4), width: w, height: h })),
    putImageData: vi.fn((img: { data: Uint8ClampedArray }) => { written = img.data; }),
  };
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(
    () => ctx as unknown as CanvasRenderingContext2D,
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function serve(set: { diffuse: Uint8ClampedArray; mask: Uint8ClampedArray }) {
  served = { '/avatars/F_RedHair.diffuse.png': set.diffuse, '/avatars/F_RedHair.mask.png': set.mask };
}

const kit = { character: 'F_RedHair', skin: '#FF8000', primary: '#0000FF', secondary: '#00FF00', hair: '#101010' };

describe('RealAvatar', () => {
  test('tints a placeholder silhouette and leaves outside pixels transparent', async () => {
    serve(PLACEHOLDER);
    render(<RealAvatar {...kit} />);
    await waitFor(() => expect(written).not.toBeNull());
    const w = written!;
    // Skin region: #FF8000 x (200/255 shade)
    expect(Array.from(w.slice(0, 4))).toEqual([
      Math.floor(255 * (200 / 255)), Math.floor(128 * (200 / 255)), 0, 255,
    ]);
    expect(w[7]).toBe(0);
  });

  test('tints the real images: skin and primary kit regions with diffuse shading', async () => {
    serve(REAL);
    render(<RealAvatar {...kit} />);
    await waitFor(() => expect(written).not.toBeNull());
    const w = written!;
    const shade = 128 / 255;
    expect(Array.from(w.slice(0, 4))).toEqual([255 * shade, 128 * shade, 0, 255].map((v, i) => (i === 3 ? v : Math.floor(v))));
    expect(Array.from(w.slice(4, 8))).toEqual([0, 0, 255, 255]); // green mask -> primary (blue), full shade
  });

  test('stays blank without throwing when the images are missing', async () => {
    served = { '/avatars/F_RedHair.diffuse.png': 'missing', '/avatars/F_RedHair.mask.png': 'missing' };
    render(<RealAvatar {...kit} />);
    const canvas = await screen.findByLabelText('F_RedHair');
    await new Promise((r) => setTimeout(r, 10));
    expect(canvas).toBeInTheDocument();
    expect(written).toBeNull();
  });

  test('requests the images from /avatars/<Character>.diffuse|mask.png', async () => {
    const asked: string[] = [];
    served = new Proxy({}, { get: (_t, k: string) => { asked.push(k); return PLACEHOLDER.diffuse; } }) as typeof served;
    render(<RealAvatar {...kit} />);
    await waitFor(() => expect(asked.length).toBe(2));
    expect(asked.sort()).toEqual(['/avatars/F_RedHair.diffuse.png', '/avatars/F_RedHair.mask.png']);
  });
});

describe('CoachPickerModal', () => {
  test('shows the five portraits from /avatars/<Gender_Color>.png (placeholder or real)', () => {
    render(<CoachPickerModal visible value={null} onDismiss={() => {}} onConfirm={() => {}} />);
    const imgs = screen.getAllByRole('img') as HTMLImageElement[];
    const srcs = imgs.map((i) => i.getAttribute('src')).sort();
    expect(srcs).toEqual([
      '/avatars/Female_Brown.png', '/avatars/Female_White.png', '/avatars/Female_Yellow.png',
      '/avatars/Male_White.png', '/avatars/Male_Yellow.png',
    ]);
    expect(COACH_APPEARANCE_OPTIONS).toHaveLength(5);
  });
});

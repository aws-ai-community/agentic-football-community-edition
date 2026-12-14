/**
 * The Unity build is fetched at deploy time. If it is absent, the viewer must
 * say so instead of showing a blank canvas.
 */
import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { UnityMatchViewer, loaderAvailable } from '../../frontend/src/components/UnityMatchViewer';

const resp = (ok: boolean, type: string) =>
  ({ ok, headers: { get: () => type } }) as unknown as Response;

afterEach(() => vi.unstubAllGlobals());

describe('loaderAvailable', () => {
  it('is false for a 404', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(resp(false, 'text/html')));
    expect(await loaderAvailable('/wasm/x.js')).toBe(false);
  });
  it('is false when the SPA HTML fallback answers with 200', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(resp(true, 'text/html')));
    expect(await loaderAvailable('/wasm/x.js')).toBe(false);
  });
  it('is false on a network error', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('down')));
    expect(await loaderAvailable('/wasm/x.js')).toBe(false);
  });
  it('is true for JavaScript', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(resp(true, 'application/javascript')));
    expect(await loaderAvailable('/wasm/x.js')).toBe(true);
  });
});

describe('UnityMatchViewer without a build', () => {
  it('shows a clear message', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(resp(true, 'text/html')));
    render(<UnityMatchViewer matchId="m1" server="wss://hub.example/m1" />);
    await waitFor(() => expect(screen.getByText(/not installed on this deployment/)).toBeTruthy());
  });
});

/**
 * Task 10A.0b — foundation: arcade theme applier + standalone API client.
 * Run: npx vitest run tests/frontend
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';

// config returns our API base only (no upstream endpoints).
vi.mock('../../frontend/src/config', () => ({
  getConfig: () => ({ API: { REST: { RestApi: { endpoint: 'https://cf.example/api/v1' } } } }),
}));

import { applyArcadeTheme } from '../../frontend/src/theme/applyArcadeTheme';
import { afColors, afFonts } from '../../frontend/src/theme/afTokens';

describe('arcade theme applier', () => {
  beforeEach(() => { document.head.innerHTML = ''; });

  it('injects the Google Fonts link once (idempotent)', () => {
    applyArcadeTheme(document);
    applyArcadeTheme(document);
    const links = document.querySelectorAll('#af-fonts');
    expect(links.length).toBe(1);
    expect(links[0].getAttribute('href')).toMatch(/Press\+Start\+2P/);
  });

  it('exposes the extracted arcade tokens', () => {
    expect(afColors.background).toBe('#0d0d0d');
    expect(afColors.heading).toBe('#00ffff');
    expect(afFonts.display).toMatch(/Press Start 2P/);
  });
});

describe('standalone API client (no upstream coupling)', () => {
  let fetchMock: any;
  beforeEach(() => {
    fetchMock = vi.fn(async (_url: string, _init: any) => ({
      ok: true, status: 200, text: async () => JSON.stringify({ ok: true }),
    }));
    (globalThis as any).fetch = fetchMock;
  });

  it('targets OUR api base with a Bearer token', async () => {
    const { afApi } = await import('../../frontend/src/services/afApi');
    await afApi.listMyTeams('tok-123');
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('https://cf.example/api/v1/teams/mine');
    expect(init.headers.Authorization).toBe('Bearer tok-123');
  });

  it('start match posts team_id + away_bot_key', async () => {
    const { afApi } = await import('../../frontend/src/services/afApi');
    await afApi.startPracticeMatch('tok', 'team-1', 'aggressive');
    const [url, init] = fetchMock.mock.calls.at(-1);
    expect(url).toMatch(/\/practice-matches$/);
    expect(JSON.parse(init.body)).toEqual({ team_id: 'team-1', away_bot_key: 'aggressive' });
  });

  it('public standings needs no token (public leaderboard)', async () => {
    const { afApi } = await import('../../frontend/src/services/afApi');
    await afApi.standings('tour-1');
    const [url, init] = fetchMock.mock.calls.at(-1);
    expect(url).toMatch(/\/tournaments\/tour-1\/standings$/);
    expect(init.headers.Authorization).toBeUndefined();
  });

  it('throws ApiError on non-ok', async () => {
    (globalThis as any).fetch = vi.fn(async () => ({
      ok: false, status: 403, text: async () => JSON.stringify({ error: 'forbidden' }),
    }));
    const { afApi, ApiError } = await import('../../frontend/src/services/afApi');
    await expect(afApi.getTeam('t', 'x')).rejects.toBeInstanceOf(ApiError);
  });

  it('gives a clear error (not a JSON syntax error) when the CDN returns an HTML page', async () => {
    // Reproduces the user-visible "Unexpected token '<' ... is not valid JSON":
    // CloudFront answers an API path with index.html. We must surface a helpful
    // message and an ApiError, not let JSON.parse blow up with a cryptic token.
    (globalThis as any).fetch = vi.fn(async () => ({
      ok: true, status: 200,
      text: async () => '<!doctype html><html><head></head><body></body></html>',
    }));
    const { afApi, ApiError } = await import('../../frontend/src/services/afApi');
    const err = await afApi.listMyTeams('tok').catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(String(err.message)).not.toMatch(/Unexpected token/);
    expect(String(err.message)).toMatch(/did not reach the API|HTML page/i);
  });
});

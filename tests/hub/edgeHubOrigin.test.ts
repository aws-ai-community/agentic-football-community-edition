/**
 * G2 — Lambda@Edge origin resolver for the SHARED Game Hub.
 *
 * The Unity client connects to a FIXED url (/ISoccerGameHub/Connect) with the
 * match id only in its join message — never in the URL. So the resolver does NOT
 * parse a match id; it routes every connection to the ONE active hub registered
 * under a fixed key. These tests verify the fixed-key lookup, the DNS-name origin
 * rewrite, and graceful handling of a missing/expired/absent hub.
 * Run: npx vitest run tests/hub/edgeHubOrigin.test.ts
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
// eslint-disable-next-line @typescript-eslint/no-var-requires
const edge = require('../../lambda/edge-hub-origin/index.js');

// Unity's real connect path — no match id in it.
function req(uri = '/ISoccerGameHub/Connect', querystring = '') {
  return { Records: [{ cf: { request: { uri, querystring, headers: {} } } }] };
}

function stubDoc(item: any) {
  return { send: vi.fn(async () => ({ Item: item })) };
}

const NOW = Math.floor(Date.now() / 1000);

describe('shared-hub edge origin resolver', () => {
  beforeEach(() => edge._setDocClient(stubDoc(undefined)));

  it('looks up the single active hub by the FIXED key (not a match id)', async () => {
    const doc = stubDoc({
      match_id: edge.ACTIVE_HUB_KEY, ip: '52.1.2.3',
      dns_name: 'ec2-52-1-2-3.compute-1.amazonaws.com', port: 8765, expires_at: NOW + 600,
    });
    edge._setDocClient(doc);
    await edge.handler(req());
    // the GetCommand key must be the fixed active-hub key
    const sentKey = doc.send.mock.calls[0][0].input.Key;
    expect(sentKey.match_id).toBe(edge.ACTIVE_HUB_KEY);
  });

  it('prefers the public DNS name as the origin domain', async () => {
    edge._setDocClient(stubDoc({
      match_id: edge.ACTIVE_HUB_KEY, ip: '52.1.2.3',
      dns_name: 'ec2-52-1-2-3.compute-1.amazonaws.com', port: 8765, expires_at: NOW + 600,
    }));
    const out = await edge.handler(req());
    expect(out.origin.custom.domainName).toBe('ec2-52-1-2-3.compute-1.amazonaws.com');
    expect(out.origin.custom.port).toBe(8765);
    expect(out.origin.custom.protocol).toBe('http');   // CloudFront terminates TLS at the edge
    expect(out.headers.host[0].value).toBe('ec2-52-1-2-3.compute-1.amazonaws.com');
  });

  it('falls back to the IP when no DNS name was registered', async () => {
    edge._setDocClient(stubDoc({ match_id: edge.ACTIVE_HUB_KEY, ip: '52.1.2.3', port: 8765, expires_at: NOW + 600 }));
    const out = await edge.handler(req());
    expect(out.origin.custom.domainName).toBe('52.1.2.3');
    expect(out.headers.host[0].value).toBe('52.1.2.3');
  });

  it('503 when no active hub is registered yet (viewer should retry)', async () => {
    edge._setDocClient(stubDoc(undefined));
    const out = await edge.handler(req());
    expect(out.status).toBe('503');
  });

  it('503 when the active hub endpoint has expired', async () => {
    edge._setDocClient(stubDoc({ match_id: edge.ACTIVE_HUB_KEY, ip: '52.1.2.3', port: 8765, expires_at: NOW - 10 }));
    const out = await edge.handler(req());
    expect(out.status).toBe('503');
  });

  it('502 when the DynamoDB lookup throws', async () => {
    edge._setDocClient({ send: vi.fn(async () => { throw new Error('ddb down'); }) });
    const out = await edge.handler(req());
    expect(out.status).toBe('502');
  });

  it('defaults the port to 8765 when the row omits it', async () => {
    edge._setDocClient(stubDoc({ match_id: edge.ACTIVE_HUB_KEY, ip: '10.0.0.9', expires_at: NOW + 600 }));
    const out = await edge.handler(req());
    expect(out.origin.custom.port).toBe(8765);
  });

  it('routes regardless of the request URL (fixed key, no match-id parsing)', async () => {
    edge._setDocClient(stubDoc({ match_id: edge.ACTIVE_HUB_KEY, ip: '10.0.0.9', port: 8765, expires_at: NOW + 600 }));
    // Any path resolves to the same active hub.
    for (const uri of ['/ISoccerGameHub/Connect', '/anything', '/']) {
      const out = await edge.handler(req(uri));
      expect(out.origin.custom.domainName).toBe('10.0.0.9');
    }
  });
});

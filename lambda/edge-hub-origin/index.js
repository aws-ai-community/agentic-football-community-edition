/**
 * G2 — CloudFront Lambda@Edge origin resolver for the SHARED Game Hub.
 *
 * Runs on the CloudFront **origin-request** event for the hub behavior. The
 * Unity client connects to a FIXED url `wss://<dist>.cloudfront.net/ISoccerGameHub/Connect`
 * and carries the match id ONLY in its MagicOnion JOIN message (after the socket
 * is open) — it is NEVER in the connection URL. So the edge cannot (and need
 * not) route per-match: there is ONE shared hub task, registered in
 * `af-hub-endpoints` under a FIXED key. This function looks up that one active
 * hub and rewrites the request origin to it. The hub then reads the match id
 * from the join and serves that match.
 *
 * Constraints handled:
 *  - Lambda@Edge forbids env vars, so the table name + region + key are inlined.
 *    The stack is us-east-1 only (Req 1.7); the table name + key are fixed by CDK.
 *  - If no (fresh) active hub is registered yet, return 503 so the viewer retries
 *    once the task (launched at match start) has registered (~20s).
 *
 * The WebSocket upgrade + custom subprotocol pass through CloudFront to the
 * custom origin unchanged (binary frames are relayed; unlike API Gateway).
 */

'use strict';

const { DynamoDBClient } = require('@aws-sdk/client-dynamodb');
const { DynamoDBDocumentClient, GetCommand } = require('@aws-sdk/lib-dynamodb');

// Inlined (Lambda@Edge has no env vars). The stack runs in us-east-1 (Req 1.7).
const REGION = 'us-east-1';
const HUB_ENDPOINTS_TABLE = 'af-hub-endpoints';
// The ONE shared hub registers itself under this fixed key (must match the hub
// task's ACTIVE_HUB_KEY). The match id is not in the URL, so there is nothing
// per-match to route on — route every connection to the single active hub.
const ACTIVE_HUB_KEY = '__active_hub__';

let doc = DynamoDBDocumentClient.from(new DynamoDBClient({ region: REGION }));

function errorResponse(status, message) {
  return {
    status: String(status),
    statusDescription: message,
    headers: { 'content-type': [{ key: 'Content-Type', value: 'text/plain' }] },
    body: message,
  };
}

exports.handler = async (event) => {
  const request = event.Records[0].cf.request;

  let item;
  try {
    const res = await doc.send(new GetCommand({
      TableName: HUB_ENDPOINTS_TABLE,
      Key: { match_id: ACTIVE_HUB_KEY },
    }));
    item = res.Item;
  } catch (e) {
    return errorResponse(502, 'endpoint lookup failed');
  }

  const nowSec = Math.floor(Date.now() / 1000);
  if (!item || !item.ip || (item.expires_at && item.expires_at < nowSec)) {
    // No active hub registered yet — the task (launched at match start) hasn't
    // registered. 503 signals "try again shortly"; the Unity client retries.
    return errorResponse(503, 'hub not ready');
  }

  const port = Number(item.port) || 8765;
  // CloudFront resolves a custom origin's `domainName` via DNS, so it MUST be a
  // hostname — a bare IP yields a 502 "couldn't resolve the origin domain name".
  // Prefer the ENI's public DNS name (resolves to the task's public IP); fall
  // back to the IP only if no DNS name was registered.
  const originDomain = String(item.dns_name || item.ip);
  request.origin = {
    custom: {
      domainName: originDomain,
      port,
      protocol: 'http',   // CloudFront terminates TLS at the edge; origin is ws://
      path: '',
      sslProtocols: ['TLSv1.2'],
      readTimeout: 60,
      keepaliveTimeout: 60,
      customHeaders: {},
    },
  };
  // The Host header must match the origin domain for the upgrade to route.
  request.headers.host = [{ key: 'Host', value: originDomain }];
  return request;
};

// Exposed for unit tests.
exports.errorResponse = errorResponse;
exports.ACTIVE_HUB_KEY = ACTIVE_HUB_KEY;
// Test seam: replace the DynamoDB document client with a stub `{ send }`.
exports._setDocClient = (d) => { doc = d; };

/**
 * Task 10.3 — narration / summary / coach-chat API.
 *
 *   GET  /matches/{id}/summary      LLM post-match summary (cached on the record)
 *   GET  /matches/{id}/narration    append-only commentary lines
 *   GET  /matches/{id}/coach-chat   the coach instruction thread
 *   POST /matches/{id}/coach-chat   add a coach instruction (delivered via teamChat)
 *   GET  /narration/models          selectable models + which are premium (cost warning)
 *
 * Narration/summary/coach-chat are stored on the af-matches item as sub-objects
 * to avoid an extra table. The summary is cached after first generation (Req
 * 8.2 `cached` flag). The Match Runner reads the coach-chat thread and injects
 * new lines into the relevant team's `teamChat` on the next tick (Req 8.3).
 */

import type { APIGatewayProxyEvent, APIGatewayProxyResult } from 'aws-lambda';
import { DynamoDBClient } from '@aws-sdk/client-dynamodb';
import { DynamoDBDocumentClient, GetCommand, UpdateCommand } from '@aws-sdk/lib-dynamodb';

import {
  generateSummary, emptyNarration, appendCoachChat, validateCoachMessage,
  DEFAULT_MODEL, PREMIUM_MODELS,
  type BedrockInvoke, type CoachChatLine,
} from './generate';
import { getPrincipal } from '../auth/principal';

const doc = DynamoDBDocumentClient.from(new DynamoDBClient({}));
const MATCHES_TABLE = process.env.MATCHES_TABLE as string;
const DEFAULT_SUMMARY_MODEL = process.env.NARRATION_MODEL || DEFAULT_MODEL;

const headers = {
  'Content-Type': 'application/json',
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Headers': 'Content-Type,Authorization',
};
const json = (statusCode: number, body: unknown): APIGatewayProxyResult => ({
  statusCode, headers, body: JSON.stringify(body),
});

async function getMatch(id: string): Promise<any | null> {
  const r = await doc.send(new GetCommand({ TableName: MATCHES_TABLE, Key: { match_id: id } }));
  return r.Item ?? null;
}

async function handleSummary(matchId: string, event: APIGatewayProxyEvent, invoke: BedrockInvoke) {
  const match = await getMatch(matchId);
  if (!match) return json(404, { error: 'match not found' });

  // Return the cached summary if present (Req 8.2 `cached`).
  if (match.summary) return json(200, { ...match.summary, cached: true });

  const modelId = event.queryStringParameters?.model || DEFAULT_SUMMARY_MODEL;
  const language = event.queryStringParameters?.lang || 'en';
  const summary = await generateSummary(match, { modelId, language, invoke, cached: false });

  await doc.send(new UpdateCommand({
    TableName: MATCHES_TABLE, Key: { match_id: matchId },
    UpdateExpression: 'SET summary = :s',
    ExpressionAttributeValues: { ':s': { ...summary, cached: true } },
  }));
  return json(200, summary);
}

async function handleGetNarration(matchId: string) {
  const match = await getMatch(matchId);
  if (!match) return json(404, { error: 'match not found' });
  return json(200, match.narration || emptyNarration());
}

async function handleGetCoachChat(matchId: string) {
  const match = await getMatch(matchId);
  if (!match) return json(404, { error: 'match not found' });
  return json(200, { chat: match.coach_chat || [] });
}

async function handlePostCoachChat(matchId: string, ownerId: string, event: APIGatewayProxyEvent) {
  const match = await getMatch(matchId);
  if (!match) return json(404, { error: 'match not found' });

  let body: any;
  try { body = JSON.parse(event.body || '{}'); } catch { return json(400, { error: 'invalid JSON' }); }
  const v = validateCoachMessage(body.text);
  if (!v.ok) return json(400, { error: v.error });

  const chat: CoachChatLine[] = match.coach_chat || [];
  const updated = appendCoachChat(chat, body.from || ownerId, v.text!);
  await doc.send(new UpdateCommand({
    TableName: MATCHES_TABLE, Key: { match_id: matchId },
    UpdateExpression: 'SET coach_chat = :c',
    ExpressionAttributeValues: { ':c': updated },
  }));
  // The Match Runner reads coach_chat and injects new lines into teamChat next tick.
  return json(201, { chat: updated });
}

function handleModels() {
  return json(200, {
    default: DEFAULT_MODEL,
    premium: [...PREMIUM_MODELS],
    cost_note: `Default ${DEFAULT_MODEL} is low-cost. Premium models cost more per match.`,
  });
}

export const handler = async (
  event: APIGatewayProxyEvent,
  invokeOverride?: BedrockInvoke,
): Promise<APIGatewayProxyResult> => {
  const method = event.httpMethod;
  const resource = event.resource || event.path || '';
  const matchId = event.pathParameters?.matchId as string;
  // Lazily load the real Bedrock invoker only when serving a real request
  // (keeps the SDK out of the unit-test import graph; tests pass invokeOverride).
  const invoke: BedrockInvoke = invokeOverride
    ?? (async (m, p) => (await import('./bedrock')).bedrockInvoke(m, p));

  try {
    if (method === 'GET' && resource.endsWith('/narration/models')) {
      return handleModels();
    }
    if (method === 'GET' && resource.endsWith('/matches/{matchId}/summary')) {
      return await handleSummary(matchId, event, invoke);
    }
    if (method === 'GET' && resource.endsWith('/matches/{matchId}/narration')) {
      return await handleGetNarration(matchId);
    }
    if (method === 'GET' && resource.endsWith('/matches/{matchId}/coach-chat')) {
      return await handleGetCoachChat(matchId);
    }
    if (method === 'POST' && resource.endsWith('/matches/{matchId}/coach-chat')) {
      const principal = getPrincipal(event as any);
      if (!principal || !principal.ownerId) return json(401, { error: 'unauthorized' });
      return await handlePostCoachChat(matchId, principal.ownerId, event);
    }
    return json(404, { error: 'not found' });
  } catch (err) {
    return json(500, { error: 'internal error', detail: String(err).slice(0, 200) });
  }
};

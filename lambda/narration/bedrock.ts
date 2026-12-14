/**
 * Task 10.3 — the real Bedrock invoker for narration/summary.
 *
 * Isolated so `index.ts` (and its tests) never statically import the Bedrock
 * SDK. The handler loads this lazily only when serving a real request in Lambda.
 * Uses the Converse-style message body that Nova + Claude models accept.
 */

import type { BedrockInvoke } from './generate';

export const bedrockInvoke: BedrockInvoke = async (modelId, prompt) => {
  const { BedrockRuntimeClient, InvokeModelCommand } = await import('@aws-sdk/client-bedrock-runtime');
  const client = new BedrockRuntimeClient({});
  const body = JSON.stringify({
    messages: [{ role: 'user', content: [{ text: prompt }] }],
    inferenceConfig: { maxTokens: 400, temperature: 0.6 },
  });
  const res: any = await client.send(new InvokeModelCommand({
    modelId, contentType: 'application/json', accept: 'application/json', body,
  }));
  const decoded = JSON.parse(new TextDecoder().decode(res.body));
  return decoded?.output?.message?.content?.[0]?.text ?? '';
};

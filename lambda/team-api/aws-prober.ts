/**
 * Task 5.3 — the AWS-backed fitness RuntimeProber.
 *
 * Isolated in its own module so `index.ts` (and its tests) never statically
 * pull in the Bedrock AgentCore SDK clients. The handler loads this lazily via
 * dynamic import only when serving a real fitness request in Lambda, where the
 * SDK is present.
 */

import { randomUUID } from 'crypto';
import type { RuntimeProber } from './fitness';

export function makeAwsProber(): RuntimeProber {
  return {
    async describe(arn: string) {
      const {
        BedrockAgentCoreControlClient, GetAgentRuntimeCommand, ListAgentRuntimeEndpointsCommand,
      } = await import('@aws-sdk/client-bedrock-agentcore-control');
      const control = new BedrockAgentCoreControlClient({});
      const runtimeId = arn.split('/').pop() as string;
      const rt: any = await control.send(new GetAgentRuntimeCommand({ agentRuntimeId: runtimeId }));
      let endpointCount = 0;
      try {
        const eps: any = await control.send(
          new ListAgentRuntimeEndpointsCommand({ agentRuntimeId: runtimeId }),
        );
        endpointCount = (eps.runtimeEndpoints || eps.agentRuntimeEndpoints || []).length;
      } catch { /* endpoints optional */ }
      return {
        status: rt.status || rt.agentRuntimeStatus || 'UNKNOWN',
        version: String(rt.agentRuntimeVersion ?? rt.version ?? ''),
        endpointCount,
      };
    },
    async invoke(arn: string, payload: unknown, sessionId?: string) {
      const { BedrockAgentCoreClient, InvokeAgentRuntimeCommand } =
        await import('@aws-sdk/client-bedrock-agentcore');
      const client = new BedrockAgentCoreClient({});
      // Reuse the caller's session id (warm session across ticks) when given.
      const runtimeSessionId = sessionId || `fitness-${randomUUID()}-${randomUUID()}`;
      const res: any = await client.send(new InvokeAgentRuntimeCommand({
        agentRuntimeArn: arn,
        runtimeSessionId,
        contentType: 'application/json',
        accept: 'application/json',
        payload: Buffer.from(JSON.stringify(payload)),
      }));
      if (res.response?.transformToString) return await res.response.transformToString();
      if (res.body?.transformToString) return await res.body.transformToString();
      return typeof res.response === 'string' ? res.response : '';
    },

    async metrics(arn: string, windowHours = 24) {
      // Best-effort CloudWatch read of the AgentCore Runtime's recent metrics.
      // Metric/namespace names vary across AgentCore versions, so we query a few
      // likely candidates and return whatever has datapoints; anything missing
      // comes back as null and the UI shows "n/a". Never throws.
      try {
        const { CloudWatchClient, GetMetricDataCommand } = await import('@aws-sdk/client-cloudwatch');
        const cw = new CloudWatchClient({});
        const runtimeId = arn.split('/').pop() as string;
        const end = new Date();
        const start = new Date(end.getTime() - windowHours * 3600 * 1000);
        const NS = process.env.AGENTCORE_METRICS_NAMESPACE || 'AWS/BedrockAgentCore';
        const dim = [{ Name: 'AgentRuntimeId', Value: runtimeId }];

        const q = (id: string, metric: string, stat: string) => ({
          Id: id,
          MetricStat: {
            Metric: { Namespace: NS, MetricName: metric, Dimensions: dim },
            Period: windowHours * 3600,
            Stat: stat,
          },
          ReturnData: true,
        });

        const res: any = await cw.send(new GetMetricDataCommand({
          StartTime: start, EndTime: end,
          MetricDataQueries: [
            q('inv', 'Invocations', 'Sum'),
            q('lat', 'Latency', 'Average'),
            q('tok', 'TokenCount', 'Sum'),
          ],
        }));
        const byId: Record<string, number | null> = {};
        for (const r of res.MetricDataResults || []) {
          const vals: number[] = r.Values || [];
          byId[r.Id] = vals.length ? vals.reduce((a, b) => a + b, 0) : null;
        }
        return {
          invocations: byId.inv ?? null,
          avgLatencyMs: byId.lat ?? null,
          tokens: byId.tok ?? null,
          windowHours,
        };
      } catch {
        return { invocations: null, avgLatencyMs: null, tokens: null, windowHours };
      }
    },
  };
}

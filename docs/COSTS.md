# Estimated costs & observability (Req 1.9, Req 10)

This document gives an **estimated** per-match and monthly cost model for a
self-hosted Agentic Football Community Edition (CE) stack, and documents the
observability (OpenTelemetry / OTEL) posture. All figures are indicative — plug
your own token counts and AWS rates into the formulas to get an exact number for
your account and region (`us-east-1`).

> Prices below are indicative on-demand Amazon Bedrock rates taken from public
> AWS/analyst sources in **August 2026** and will drift. Always confirm against
> the [Amazon Bedrock pricing page](https://aws.amazon.com/bedrock/pricing/) and
> [Amazon Nova pricing](https://aws.amazon.com/nova/pricing/) for your region.
> Content rephrased for compliance with licensing restrictions.

---

## 1. Observability / OTEL is OFF by default (Req 10.2)

To avoid surprise CloudWatch metric/trace costs, **agent-runtime OpenTelemetry is
disabled by default** across all 15 bundled bot AgentCore runtimes. This is
enforced in three coordinated layers so it can't be accidentally left on:

| Layer | Where | What it does |
|-------|-------|--------------|
| Build spec | `lambda/bots/manifest.py` (`observability_enabled: False` on every spec) | Source of truth; flows into the generated `bot-teams.generated.json`. |
| Infrastructure | `infrastructure/lib/bot-runtimes.ts` (`OTEL_SDK_DISABLED = String(!spec.observability_enabled)`) | Sets `OTEL_SDK_DISABLED=true` as an env var on each `AWS::BedrockAgentCore::Runtime`. |
| Container image | `infrastructure/bot-agent/Dockerfile` (`ENV OTEL_SDK_DISABLED=true`, no `aws-opentelemetry-distro`, no `opentelemetry-instrument` wrapper) | Belt-and-suspenders: the SDK is off even if the env var is cleared. |

The CDK assertion `each bot runtime has OTEL disabled and PUBLIC network`
(`infrastructure/test/cdk-stack.test.ts`) guards this at build time.

### Turning tracing ON (opt-in)

A deployer who explicitly wants tracing must change **both** the app layer and the
image layer, or the image `ENV` will keep the SDK disabled:

1. Flip `observability_enabled` to `True` in `lambda/bots/manifest.py`, then
   regenerate the artifact: `python3 lambda/bots/generate.py`. This makes
   `bot-runtimes.ts` emit `OTEL_SDK_DISABLED=false` for each runtime.
2. Edit `infrastructure/bot-agent/Dockerfile` to install
   `aws-opentelemetry-distro`, wrap the entrypoint with `opentelemetry-instrument`,
   and remove/override `ENV OTEL_SDK_DISABLED=true`.

Expect additional CloudWatch (metrics/traces/logs) charges once enabled.

---

## 2. What drives cost per match (Req 10.4 — bounded LLM usage)

Match LLM usage is **deterministic and bounded**, which is what makes the cost
predictable. The engine constants (`lambda/engine/constants.py`) fix it:

| Parameter | Value | Constant |
|-----------|-------|----------|
| Decision-tick cadence | every 2.0 s | `DECISION_TICK_S = 2.0` |
| Regulation length | 120 s | `MATCH_SECONDS = 120` |
| Golden goal (max extra) | 30 s | `GOLDEN_GOAL_SECONDS = 30` |
| Absolute cap | 150 s | `MATCH_MAX_SECONDS = 150` |
| Players invoked per tick | 10 (5 HOME + 5 AWAY) | `PLAYERS_PER_TEAM = 5` |

- **Decision ticks per match:** regulation = 120 / 2 = **60**; worst case (full
  golden goal) = 150 / 2 = **75** (`lambda/runner/runtime_budget.py`).
- **Agent (Bedrock/AgentCore) invocations per match:** 10 per tick ×
  ticks = **600 typical**, **750 worst case**. Every player is invoked every tick
  (a timeout/error just means "hold last command"), so the count is fixed.

Bot agents use one Nova model per position
(`lambda/bots/manifest.py` `POSITION_MODEL`):

| Position | Model |
|----------|-------|
| GK | `us.amazon.nova-micro-v1:0` |
| DEF | `us.amazon.nova-lite-v1:0` |
| MID | `us.amazon.nova-pro-v1:0` |
| FWD1 | `us.amazon.nova-micro-v1:0` |
| FWD2 | `us.amazon.nova-lite-v1:0` |

So an **AWAY bot team over a 60-tick match** makes: `2×60 = 120` nova-micro,
`2×60 = 120` nova-lite, `1×60 = 60` nova-pro calls. The **HOME** team uses
whichever models the player's own agents call. Narration / summary / coach-chat
default to the low-cost `us.amazon.nova-micro-v1:0` (`NARRATION_MODEL` in
`infrastructure/lib/cdk-stack.ts`) and are **on-demand** (one call per request),
not per tick.

### Per-match Bedrock estimate (indicative)

Bedrock is billed per token: `cost = (input_tokens/1e6)×in_rate + (output_tokens/1e6)×out_rate`.

Indicative on-demand rates (us-east-1, Aug 2026, per **1M tokens**):

| Model | Input | Output |
|-------|-------|--------|
| Nova Micro | ~$0.035 | ~$0.14 |
| Nova Lite | ~$0.06 | ~$0.24 |
| Nova Pro | ~$0.80 | ~$3.20 |

Assume a per-invocation budget of **~1,500 input tokens** (compact game-state
payload) and **~120 output tokens** (a short command list). For **one bot team**
over a 60-tick match:

| Model | Calls | Input tok | Output tok | ≈ Cost |
|-------|-------|-----------|-----------|--------|
| Nova Micro | 120 | 180,000 | 14,400 | ~$0.0083 |
| Nova Lite | 120 | 180,000 | 14,400 | ~$0.0143 |
| Nova Pro | 60 | 90,000 | 7,200 | ~$0.0950 |
| **Bot team subtotal** | **240** | | | **~$0.12** |

A **practice match** is one bot team (AWAY) + the player's own 5 agents (HOME).
If the player also runs low-cost Nova models the HOME side is comparable, so a
single practice match's **Bedrock** cost is on the order of **$0.10–$0.30**,
dominated by Nova Pro (the MID slot). Narration/summary (Nova Micro, on-demand)
adds well under **$0.01** per request.

> The single biggest lever is the **MID model**: Nova Pro is ~20–50× the
> per-token price of Micro/Lite. Swapping MID to Nova Lite roughly halves the
> per-match Bedrock cost.

---

## 3. Other billable AWS resources

Beyond Bedrock, the stack provisions (see `infrastructure/lib/*.ts`):

| Service | Resource(s) | Billing note |
|---------|-------------|--------------|
| Lambda | ~10 functions inc. the Python **Match Runner** (1024 MB, up to 14 min) | Per-request + GB-seconds. The Match Runner is the heavy one: ~0.5–2 min/match typical. |
| DynamoDB | `af-teams` (3 GSIs), `af-agents`, `af-matches` (2 GSIs), `af-match-frames`, `af-tournaments` (GSI), `af-standings`, `af-sessions`, `af-user-profiles`, `af-bot-teams`, `af-hub-endpoints` | All **PAY_PER_REQUEST** (on-demand). Most tables have **PITR** enabled (adds a small backup cost); `af-hub-endpoints` has TTL cleanup. |
| S3 | frontend/hosting bucket (also hosts the ~150 MB Unity WebGL build) + frame-stream bucket (180-day lifecycle) | Storage + requests + data transfer. Frame + raw-reply JSON per match. |
| CloudFront | 2 distributions: the SPA (S3 + `/api/*` → API Gateway) and the **Game Hub** (WebSocket → Lambda@Edge dynamic origin) | Requests + egress; **~$0 idle** (free tier). Unity build download dominates first-load transfer. |
| Game Hub (Fargate) | **on-demand** task per match (0.25 vCPU / 0.5 GB), launched via `ecs RunTask`, self-terminates when idle | **~$0 idle** — bills only for the minutes a match is watched (fractions of a cent/match). No standing service or load balancer. |
| Lambda@Edge | `af-hub-origin-resolver` (origin-request, dynamic hub origin) | Per-request; runs on the WS upgrade (one-off per connection). |
| API Gateway | 1 REST API hosting all `/v1` routes | Per-request. |
| Cognito | 1 user pool + app client + admin group | Monthly active users (admins only; players use team codes). |
| Secrets Manager | `af-player-session-secret` | Per-secret/month + API calls. |
| AgentCore | 15× `AWS::BedrockAgentCore::Runtime` + ECR images | Invocation-billed; ECR image storage. |

**Rough cost ranking:** Bedrock/AgentCore Nova invocations (dominant) >
Match Runner Lambda compute > CloudFront/S3 transfer (Unity build) >
DynamoDB on-demand + PITR > API Gateway / Cognito / Secrets Manager (minor). The
Game Hub adds **no standing cost** — it's on-demand Fargate + edge compute, ~$0
between matches.

---

## 4. Monthly estimate (worked example)

Let `M` = matches played per month. Using **~$0.20 Bedrock/match** (mixed
models), plus ~$0.01/match for Match Runner Lambda compute and negligible
DynamoDB/S3 per match:

| Matches/month (`M`) | Bedrock (~$0.20×M) | Lambda (~$0.01×M) | Fixed baseline* | **Est. total/month** |
|---------------------|--------------------|--------------------|-----------------|----------------------|
| 100 | ~$20 | ~$1 | ~$3–5 | **~$25–30** |
| 1,000 | ~$200 | ~$10 | ~$3–5 | **~$215–220** |
| 5,000 | ~$1,000 | ~$50 | ~$3–5 | **~$1,050–1,060** |

\* Fixed baseline ≈ CloudFront/S3 storage + Secrets Manager + Cognito (a handful
of admins) + DynamoDB PITR at low volume. Idle infrastructure cost is low because
everything is serverless / on-demand — with **zero matches**, the stack costs a
few dollars a month (mostly S3 storage of the Unity build + Secrets Manager).

### Cost-control checklist

- Keep OTEL **off** (default) unless actively debugging.
- Prefer the **default Nova Micro** for narration/summary; the UI warns before a
  premium model is selected (Task 10A.5).
- Tune bot MID off Nova Pro if per-match cost matters more than fidelity.
- Run `cdk destroy` when you're done — the stack removes all resources it created
  (Req 1.8), so a torn-down stack costs nothing.

---

## 5. Raw per-tick agent replies (Req 10.1)

Every agent's **verbatim per-tick reply** (the ground truth of what each agent
decided) is captured by the engine (`TickContext.raw_replies` in
`lambda/engine/tick.py`) and persisted per match to S3 at
`matches/{match_id}/raw-replies.json`, with a `raw_replies_ref` pointer stored on
the `af-matches` record (`lambda/runner/match_runner.py` +
`lambda/runner/handler.py`). Each tick entry records, per invoked player:
`team_id, player_id, outcome, held, text` (the verbatim model reply),
`latency_ms, error, n_commands`.

An owner can query it via **`GET /v1/matches/{matchId}/raw-replies`** (owner-scoped;
`lambda/practice-match/index.ts`), which returns `{ match_id, ticks: [...] }`.
Diagnostics for a failed/timed-out invocation are recorded without leaking
credentials — agent ARNs may be shown to the owning user, but no secrets are
logged (Req 10.5).

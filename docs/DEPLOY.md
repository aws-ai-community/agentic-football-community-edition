# Deploy & end-to-end runbook (Req 1.1 / 1.5 / 1.6 / 1.8 / 6)

The single-command deploy of the Agentic Football Community Edition, the full
happy-path walkthrough (admin → tournament → player → match → standings), and
teardown. Everything runs in **`us-east-1`** (Bedrock / AgentCore availability,
Req 1.7).

> **Status (v0.1).** The stack synthesises from the CDK tree. The Game Hub is
> **on-demand ($0 idle)** and serves **trust-free `wss://`** on the CloudFront domain,
> so **no domain or ACM cert is required**. Team-code players can use all player routes.
---

## 0. Prerequisites

- An AWS account + credentials for **us-east-1** with permissions for CloudFormation,
  Cognito, DynamoDB, S3, CloudFront, API Gateway, Lambda, ECR, Bedrock/AgentCore,
  Secrets Manager, IAM.
- **Node.js ≥ 22** and **npm**.
- **Docker running** — CDK builds one container image at deploy time (the Game Hub,
  amd64). The 15 bot agents deploy via **AgentCore CodeZip** (no Docker, no per-agent image).
- **The sample agents repo, cloned next to this one.** The 15 bot runtimes are built from
  `agentic-football-sample-agents/` in
  [aws-ai-community/sample-ai-possibilities](https://github.com/aws-ai-community/sample-ai-possibilities).
  Clone it as a sibling directory of this repository:
  ```bash
  # from the directory that contains this repo
  git clone https://github.com/aws-ai-community/sample-ai-possibilities
  ```
  Layout: `<parent>/agentic-football-community-edition/` and `<parent>/sample-ai-possibilities/`.
  `cdk synth`/`deploy` fails with a clear message if the folder is missing. To keep it
  elsewhere, set `AF_SAMPLE_AGENTS_DIR` to the `agentic-football-sample-agents` directory.
- **`uv` (recommended) or `python3` + `pip`, and internet access to PyPI at synth time.**
  AgentCore does not install Python dependencies for you, so `cdk synth`/`deploy` installs each
  agent's dependencies (`strands-agents`, `bedrock-agentcore`, ...) into the code zip for
  **linux/arm64, Python 3.12** (binary wheels only, so no Docker or compiler is needed and it
  works the same on Linux and macOS). Install uv with `curl -LsSf https://astral.sh/uv/install.sh | sh`.
  Results are cached in `.bot-deps-cache/` (git-ignored), so only the first synth is slow; delete
  that folder to force a reinstall. The pip fallback needs `requirements.txt` in each agent.
- **AWS CDK CLI** — bundled as a dev dependency (`npx cdk` / `npm run …` use it; no global install).
- Outbound internet from the deploy: the stack's fetch Lambda downloads the Unity viewer
  from AWS's public site (see "Unity viewer build" below).
- Bootstrap the account once for CDK assets (run from the repo root):
  `npx cdk bootstrap aws://<ACCOUNT_ID>/us-east-1`.

Enable model access in the Bedrock console for the Amazon **Nova micro/lite/pro**
models (agents + narration) in us-east-1.

---

## 1. Single-command deploy (Req 1.1)

Run from the **repo root** (the `cdk.json` app entry lives there):

```bash
npm install                          # workspaces: frontend, infrastructure, lambda
export CDK_DEFAULT_REGION=us-east-1
npm run deploy                       # = npx cdk deploy --all ; provisions the whole stack
```

This provisions auth, hosting, the API, all data stores, the 15 bot AgentCore (CodeZip)
runtimes, the Game Hub (CloudFront + on-demand Fargate, no standing cost), and
seeds the initial admin — **no manual console steps** (Req 1.1). On completion
CDK prints the stack **outputs** (Req 1.5):

| Output | What it is |
|--------|-----------|
| `UserInterfaceDomainName` | the CloudFront HTTPS URL of the web app |
| `AdminPassword` | the generated initial admin password (**shown once**) |
| `GameHubUrl` | the trust-free `wss://` Game Hub base (CloudFront) for the Unity viewer |
| `AvatarStatus` | `extracted` when the real avatar images were provisioned; `partial` or `placeholders` otherwise |
| `BotTeamsTableName` | the `af-bot-teams` table (3 opponents seeded) |
| `BotRuntimeCount` | should be `15` |
| `AgentCoreRuntimeRoleArn` | role to use when a player provisions their own agent runtime |

The seeded admin username is **`admin@agenticfootball.community`** (override with
the `ADMIN_EMAIL` env at deploy). Save the `AdminPassword` — it is only emitted on
the first deploy.

### The Game Hub (match viewer) — on-demand, $0 idle, no cert or domain

Live/replay viewing works **out of the box** — no domain and no certificate.
The hub serves browser-trusted `wss://` on the CloudFront domain (its own
`*.cloudfront.net` cert). It costs **~$0 when idle** because the actual hub is a
Fargate task launched **only when a match is played**, and it
shuts itself down about 10 minutes after the last match. How it works:

1. When a match is started or opened, the SPA/API launches the shared hub
   Fargate task (`ecs RunTask`) if none is usable. The hub registers its public IP
   in the `af-hub-endpoints` DynamoDB table and refreshes it every minute.
2. The viewer connects to `wss://<GameHubUrl>/...`. A CloudFront Lambda@Edge
   origin-request function reads the hub's address from DynamoDB and routes the
   WebSocket to it.
3. The hub shuts itself down about 10 minutes after the last match (see below),
   and an hourly reaper Lambda stops anything left running.

#### Shutdown settings

Layer 1 is the hub itself. Layer 2 is the reaper (a backstop only). All values
are CDK context (`npx cdk deploy -c postMatchGraceSeconds=300 ...`) or props of
`createGameHub`, and are wired into the task definition and the reaper.

| Setting (context key) | Env | Default | Meaning |
|---|---|---|---|
| `idleTimeoutSeconds` | `IDLE_TIMEOUT_S` | 300 | Kept for compatibility. The exit after the last match uses the grace below. |
| `startupTimeoutSeconds` | `STARTUP_TIMEOUT_S` | 600 | Hub exits if no match join arrives this long after it starts. |
| `postMatchGraceSeconds` | `POST_MATCH_GRACE_S` | 600 | Hub exits this long after the last match finished (or the last join of a match in play), even if a viewer is still connected to the finished match. Viewer sockets get a normal close. |
| `maxTaskLifetimeSeconds` | `MAX_TASK_LIFETIME_S` | 3600 | After this the hub drains: it refuses new matches (its endpoint row is removed, so the next match starts a fresh hub), finishes matches in play, then exits with no grace wait. |
| `maxMatchDurationSeconds` | `MAX_MATCH_DURATION_S` | 1200 | A match in play longer than this is stuck. Only then is it ended (logged as an error) and the hub exits. |
| `reaperSchedule` | n/a | `rate(1 hour)` | EventBridge schedule of the reaper Lambda `af-game-hub-reaper` (`rate(...)` or `cron(...)`). |

A match in play is never ended by the lifetime cap. The reaper applies the same
rule: it never stops a task with a match in play unless that match is stuck
beyond `maxMatchDurationSeconds` plus a 5-minute margin. It stops tasks that are
over the lifetime cap or idle past the grace (each plus the margin) with no match
in play, or that never wrote a status row, and removes stale rows from
`af-hub-endpoints`. Every stop is logged with its reason in the reaper's
CloudWatch log group. The hub writes a `task:<taskArn>` status row (heartbeat,
matches in play, last activity) that the reaper reads. Its IAM is limited to
`ecs:ListTasks` (cluster condition), `ecs:DescribeTasks`/`ecs:StopTask` on tasks
of the `af-game-hub` cluster, and `dynamodb:Scan`/`DeleteItem` on the endpoints table.

There's nothing to configure. (First connection after launch may 503 for a few
seconds while the task boots and registers — the viewer retries.)

---

### Unity viewer build — fetched into your account at deploy time

The Unity match viewer is AWS's client. It is not included in this repository or
redistributed by it. During `cdk deploy`, a custom resource (the `UnityFetchFunction` Lambda)
downloads it from AWS's public site into your frontend bucket under `wasm/`, for your own use,
then invalidates CloudFront for `/wasm/*`. It fetches the Build files, `StreamingAssets`
(videos, `aa/settings.json`, `aa/catalog.bin`) and every Addressables bundle listed in the
catalog (~150 MB, 27 files), sets the right `Content-Type` per file, and records each file's
size and SHA-256 in `wasm/.unity-build-manifest.json` (summary in the `UnityBuildFileCount` and
`UnityBuildManifestSha256` stack outputs). If any download fails, the deploy fails with the
URL and reason.

The avatar art (player sprites and coach portraits) comes from the same AWS-hosted viewer
files. A second custom resource (the `AvatarExtractFunction` Lambda, with UnityPy and Pillow in a
layer) runs after the fetch, reads the `character_*` and `coach_*` bundles from your bucket's
`wasm/` prefix and writes the 17 PNGs under `avatars/` in your own account. This also works with
`unityBuildSource=local`. If extraction fails, the deploy still succeeds: a warning is logged
(the Lambda's CloudWatch log) and generic placeholder images are served instead. The
`AvatarStatus` output shows `extracted`, `partial` or `placeholders`, and
`avatars/.avatar-manifest.json` lists each file and any reason. It re-runs on the same rules as
the fetch (`unityBuildVersion` or `unityBuildSourceUrl` changes). Building the layer needs
Python 3 with pip and access to PyPI at synth time (or Docker, as a fallback).

| Setting (stack prop or `-c key=value`) | Default | Meaning |
|---|---|---|
| `unityBuildSourceUrl` | `https://agentic-football.aws.dev/wasm/` | where to download from (point it at a mirror if you have one) |
| `unityBuildVersion` | `1` | change it to re-fetch; deploys that leave it unchanged do not touch the build |
| `unityBuildSource` | `fetch` | `local` uploads `.unity-build/wasm/` instead (offline deploys) |

Manual fallback: `./download-unity-build.sh` downloads the same set into `.unity-build/wasm/`
(git-ignored; it takes `SRC=<url>` to override the source). Then
`npx cdk deploy -c unityBuildSource=local`.

On `cdk destroy` the objects the fetch wrote are removed, then the bucket (which is
auto-emptied) is deleted.

## 2. End-to-end happy path

Open the `UserInterfaceDomainName` URL. Steps 2a–2f are the Req 6 happy path.

### 2a. Admin logs in
Sign in with `admin@agenticfootball.community` + the `AdminPassword` output. The
**Admin** nav link appears (admin-only; gated by the `cognito:groups=admin` claim).

### 2b. Admin creates a tournament + mints team codes
Sign in on the **Admin** tab (Cognito email + password). In **Admin →
tournaments**: the console lists existing tournaments on load; create one (note
the **event code**), pick it from the "Manage a tournament" selector, advance its
lifecycle (draft → registration → in_progress), and **mint a team code** (the
minted codes are listed under the selected tournament). Grab the **public
leaderboard link** (an absolute `https://<cloudfront>/e/<slug>/` URL that anyone
can open **without logging in** to see the tournament's 3/1/0 standings).
Tournaments and codes persist — they reload on every visit.

- API: `GET /v1/admin/tournaments` (list), `POST /v1/admin/tournaments` (create),
  `PUT …/status`, `POST …/team-codes`, `GET …/team-codes`, `POST …/public-link`
  (all Cognito-authed admin).

### 2c. Player signs in with a team code
On the sign-in screen, the **Player (team code)** tab is the default. The player
pastes the team code the admin minted (or self-registers via an event code first)
— **no email/password**. The team code is the player's credential:
- `POST /v1/tournaments/register  { event_code, team_name }` → returns a `team_code`.
- `POST /v1/teams/login  { team_code }` → returns a scoped **session token**
  (the code is the secret; no username/password — Req 1.3b).

The SPA stores that session token and sends it as `Authorization: Bearer <token>`
on all player routes (the dual-mode authorizer accepts it). Every
read/write is scoped to the caller's own team (`owner_id`). The player lands on
**My Team**; admins (who don't own a team) see guidance there pointing to the
team-code model.

### 2d. Player builds a team + deploys 5 agents
Create/edit the team, pick a formation, and set each of the 5 agent slots to a
deployed AgentCore runtime ARN (see **Deploy your agents** guide in-app). Run a
**fitness test** per slot; the team is "playable" once all 5 slots hold valid ARNs.

### 2e. Play a practice match vs a bot + watch it (Track B)
In **Play a match**: pick a bundled bot opponent (balanced / aggressive /
defensive) and kick off. `POST /v1/practice-matches` starts an async Match Runner;
the UI polls `GET /v1/sessions/{id}`. On completion the **Unity (Track B) viewer**
launches the on-demand **Game Hub** (`POST /v1/matches/{id}/hub`) and connects to
`wss://<GameHubUrl>/<matchId>` for replay — trust-free, no cert/domain (see §1).

Post-match, the **summary panel** generates an AI recap (default low-cost Nova
model; premium models are opt-in behind a cost warning). Raw per-tick agent
replies are queryable at `GET /v1/matches/{id}/raw-replies` (Req 10.1).

### 2f. Standings update
A tournament match recomputes standings (3/1/0). View them in **History &
standings** or via the public leaderboard link:
`GET /v1/tournaments/{id}/standings` (public, no auth — Req 9.3).

---

## 3. Teardown (Req 1.8)

```bash
npm run destroy                      # = npx cdk destroy --all  (from the repo root)
```

Removes everything the stack created — Cognito pool, DynamoDB tables (all
`RemovalPolicy.DESTROY`), the S3 buckets (`autoDeleteObjects`), CloudFront, the API,
the Lambdas, the 15 AgentCore runtimes + ECR images, and the player-session secret.
A destroyed stack costs nothing.

---

## 4. Verify before you trust it

Run the automated suites locally (all green as of Task 11.4):

```bash
# CDK assertions (stack shape, routes, tables/GSIs, OTEL-off, 15 runtimes)
cd infrastructure && npx jest && npx tsc --noEmit -p tsconfig.json

# Engine + hub (Python)
PYTHONPATH=lambda python3 -m pytest lambda/engine/tests lambda/hub/tests -q

# Frontend
npx vitest run && (cd frontend && npx tsc --noEmit)
```

Expected: all suites pass and tsc is clean.

---

## 5. Notes

- **Player-route auth.** A dual-mode authorizer accepts team-code players and Cognito
  admins on all player routes; owner-scoping is enforced in-handler.
- **Game Hub.** On-demand Fargate per match behind CloudFront + Lambda@Edge (dynamic
  origin from DynamoDB). Trust-free `wss://` on the CloudFront domain, no cert, no
  domain, ~$0 idle. Nothing to configure.
- **First deploy.** Needs Docker for the single Game Hub image and a bootstrapped
  account. The 15 bot agents use AgentCore CodeZip (dependencies installed at synth), no Docker.

---

## 6. Troubleshooting (first deploy)

- **Lambda@Edge fails to create / update.** Lambda@Edge functions must live in
  **us-east-1** (they do here) and replicate to edge locations, which can take a
  few minutes; a `cdk deploy` may wait on this. Deleting the stack can also be slow
  because replicated edge functions must be removed first — `cdk destroy` handles
  it but may take longer than usual.

- **Live match viewer shows a brief error before playing.** On first open the
  viewer POSTs `/v1/matches/{id}/hub` to launch the on-demand hub task; the edge
  returns `503` for a few seconds until the task boots and registers its IP. The
  viewer retries — this is expected on a cold start.

- **`Sample agents not found` at synth.** Clone
  `https://github.com/aws-ai-community/sample-ai-possibilities` next to this repo (section 0).
- **Bot runtime `CREATE_FAILED`: "runtime process exited unexpectedly".** The runtime log shows
  `ModuleNotFoundError: No module named 'bedrock_agentcore'` when dependencies were not bundled
  into the zip. Current versions bundle them at synth; see the `uv` prerequisite.
- **`cdk deploy` prompts to install the CDK CLI.** Run from the **repo root** (the
  CLI is a dev dependency there); `npm run deploy` uses the local `npx cdk`.

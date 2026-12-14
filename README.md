# Agentic Football Community Edition

A self-hostable recreation of the Agentic Football game — deploy the whole thing into your own
AWS account with a single command.

This is an unofficial community project. It is not affiliated with, endorsed by or supported by
Amazon Web Services (AWS). Agentic Football and the Unity match viewer belong to AWS; the viewer is
not included in this repository and is fetched from AWS's public site at deploy time.

What's inside:

- **Auth (two tiers)** — Cognito admins (SRP, `admin` group) manage tournaments/teams; players
  log in with a **team code** exchanged for a scoped session (no username/password).
- **Match engine** — a reasonably faithful pitch and game engine, 120s + golden-goal simulation, agent decisions every ~2s (10 AgentCore invocations/tick), the full command set, and
  a stamina model.
- **Bots** — 15 bundled AgentCore runtimes (3 opponent teams × 5 positions), OTEL off by default.
- **Web UI** — our own React + CloudScape SPA theme.
- **Hosting** — S3 + CloudFront SPA with runtime config; single-command CDK deploy + teardown.

> **Status: v0.1.** Deploy + end-to-end steps are in **`docs/DEPLOY.md`**.

## Structure

- `frontend/` — React + CloudScape SPA (team, match, history/standings, admin, deploy-agents).
- `infrastructure/` — AWS CDK app (auth, hosting, data layer, APIs, bot runtimes, match runner).
- `lambda/` — engine, runner, bots, team/agent API, auth, practice-match, narration, admin-api,
  team-login, hub.
- `docs/` — `DEPLOY.md` (deploy + e2e runbook) and `COSTS.md` (cost model + OTEL posture).

## Deploy

Everything runs in **`us-east-1`**. Full runbook, outputs and troubleshooting: **`docs/DEPLOY.md`**.

**Prerequisites**
- AWS credentials for the target account in `us-east-1`.
- Bedrock model access enabled for Amazon **Nova micro / lite / pro** in `us-east-1`.
- **Node.js >= 22** and npm.
- **Docker running** (only the Game Hub image is built; amd64).
- **`uv`** (recommended) or `python3` + `pip`, with internet access to PyPI. The 15 bot agents
  deploy via AgentCore **CodeZip**, and their Python dependencies are installed for
  linux/arm64 at synth time. Install uv with `curl -LsSf https://astral.sh/uv/install.sh | sh`.

**1. Clone this repo and the sample agents side by side** (the bots are built from them):
```bash
git clone https://github.com/aws-ai-community/agentic-football-community-edition
git clone https://github.com/aws-ai-community/sample-ai-possibilities
# To keep the sample agents elsewhere instead:
# export AF_SAMPLE_AGENTS_DIR=/path/to/sample-ai-possibilities/agentic-football-sample-agents
```

**2. Install, bootstrap (once per account) and deploy** — from the repo root:
```bash
cd agentic-football-community-edition
npm install
export AWS_REGION=us-east-1 CDK_DEFAULT_REGION=us-east-1
npx cdk bootstrap aws://<ACCOUNT_ID>/us-east-1     # first time only
npm run deploy                                      # = npx cdk deploy --all
```
A first deploy takes about 10 minutes. It also downloads the Unity viewer from AWS's public
site into your own bucket (see below). When it finishes, CDK prints the stack outputs:
- `UserInterfaceDomainName` — the web app URL.
- `AdminPassword` — the initial admin password for `admin@agenticfootball.community`
  (**shown once**, save it).
- `GameHubUrl`, `BotRuntimeCount` (should be `15`), `UnityBuildFileCount` (should be `27`).

The match server shuts itself down about 10 minutes after the last match; an hourly safety check stops anything left running.

**3. Tear down**
```bash
npm run destroy                                     # = npx cdk destroy --all
```
The Game Hub uses a Lambda@Edge function. AWS removes its edge replicas some time after the
CloudFront distribution is deleted, so the first delete can end in `DELETE_FAILED` on
`af-hub-origin-resolver`. Wait 30–60 minutes and run `npm run destroy` again.

## Getting started (after the deploy)

**1. Find your site URL and admin login.** They're printed at the end of `npm run deploy`. You can
show them again at any time:
```bash
aws cloudformation describe-stacks --stack-name AgenticFootballCommunityEditionStack \
  --region us-east-1 --query "Stacks[0].Outputs[?OutputKey=='UserInterfaceDomainName' || OutputKey=='AdminPassword']" \
  --output table
```
- `UserInterfaceDomainName` is the web app URL.
- The admin username is `admin@agenticfootball.community` (set `ADMIN_EMAIL` before the first
  deploy to use another address). The password is the `AdminPassword` output. Keep it private.

**2. Sign in as the admin.** Open the site and pick the **Admin** tab on the sign-in screen.
Enter the email and password above and choose **Sign in as admin**. An **Admin** link appears in
the side menu.

**3. Create a tournament and team codes.** Open **Admin** (the *Admin — tournaments* page):
1. Type a name under **Create a tournament** and choose **Create**. It appears in the
   **Competitions** table with its event code.
2. Select the tournament in the table. Under **Advance lifecycle**, move it from *draft* to
   *registration* (and to *in_progress* when the competition starts).
3. Under **Team codes**, choose **Mint code** (optionally with a team name), or use
   **Mint several at once** to create a batch with generated team names. Each code is listed
   under the tournament.
4. Optional: choose **Public leaderboard link** to get a standings page anyone can open without
   signing in.

Give each team its team code.

**4. Sign in with a team code.** Sign out, then on the sign-in screen use the
**Player (team code)** tab (the default). Paste the code and choose **Join with team code**.
There's no email or password; the team code is the login, so keep it private. You land on
**My Team**.

**5. Set up the team.** On **My Team**, set the team name, coach, formation and kits. For each of
the 5 players (GK, DEF, MID, FWD1, FWD2), enter an **Agent runtime ARN**: an AgentCore runtime
you've deployed for that position. The **Deploy your agents** page in the side menu shows how;
use the `AgentCoreRuntimeRoleArn` stack output as the runtime role. Choose **Save changes**, then
**Test all agents** (or **Test** per player). The team can play once all 5 agents pass.

**6. Play.** Open **Play a match**, pick one of the built-in bot opponents (balanced, aggressive
or defensive), kick off and watch it live. Results appear under **History & standings**.

The full walkthrough and troubleshooting are in `docs/DEPLOY.md`.

## Development

```bash
npm install
cd infrastructure && npx jest && npx tsc --noEmit -p tsconfig.json   # CDK assertions + typecheck
PYTHONPATH=lambda python3 -m pytest lambda/engine/tests lambda/hub/tests -q   # engine + hub
cd frontend && npx tsc --noEmit                                      # frontend typecheck
npx vitest run                                                       # frontend + shared tests
```


## Unity match viewer (AWS's client, not included)

The match viewer is the Unity WebGL client published by AWS. It is **not included in this
repository and is not redistributed by it**. The deploy fetches it from AWS's public site
(`https://agentic-football.aws.dev/wasm/`) into the S3 bucket of your own AWS account, for your
own use. The files (Build/*, StreamingAssets/*, including the videos and every Addressables
bundle listed in `catalog.bin`) are copied under the `wasm/` prefix and served by your
CloudFront distribution. Sizes and SHA-256 checksums of what was fetched are written to
`wasm/.unity-build-manifest.json` in the bucket and summarised in the stack outputs.

- Source URL: stack prop / context `unityBuildSourceUrl` (for example a mirror you host).
- Re-fetch: change `unityBuildVersion`. Routine deploys leave the fetched build alone.
- Offline: `./download-unity-build.sh` downloads the same files into `.unity-build/wasm/`
  (git-ignored); deploy with `-c unityBuildSource=local` to upload them instead.

If the build is missing, the viewer page says so instead of showing a blank canvas.

Avatar art comes from the same AWS-hosted viewer files and is extracted into your own account at deploy time.
See `docs/DEPLOY.md`.

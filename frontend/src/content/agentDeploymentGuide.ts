/**
 * Task 5.4 — the player agent-deployment guide (content, single source of truth).
 *
 * Explains how a player deploys their own 5 agents as Bedrock AgentCore runtimes
 * — mirroring the bundled sample agents at
 * `sample-ai-possibilities/agentic-football-sample-agents/` — then pastes the 5
 * runtime ARNs into their team slots. Includes the per-tick input/output
 * contract (Req 2.6). Kept as data so it can be rendered by the guide page and
 * asserted by tests.
 */

export const SAMPLE_AGENTS_REPO_PATH =
  'sample-ai-possibilities/agentic-football-sample-agents';

/** The exact per-tick input payload an agent receives (mirrors AGENT-INPUT). */
export const SAMPLE_TICK_INPUT = `{
  "gameState": {
    "tick": 42,
    "gameTime": 84.0,
    "playMode": "OPEN_PLAY",
    "score": { "home": 1, "away": 0 },
    "ball": {
      "position": { "x": 1.2, "y": -0.3 },
      "velocity": { "x": 0.4, "y": 0.0 },
      "isFree": false,
      "possessionAgentId": "agentId_2"
    },
    "players": [ /* all 10 players: teamCode, agentId, position, velocity, stamina, ... */ ],
    "teamChat": [ /* latest coach lines for YOUR team */ ]
  },
  "teamId": 0,
  "myPlayers": [2]
}`;

/** The reply contract: a JSON array of commands for the controlled player. */
export const SAMPLE_COMMAND_REPLY =
  '[{"commandType":"SHOOT","playerId":4,"parameters":{"aim_location":"BL","power":0.7},"duration":0}]';

export interface GuideStep {
  title: string;
  body: string;
}

/**
 * CLI path — deploy from your own machine or AWS CloudShell (you run commands).
 * This is the original flow; kept as DEPLOY_STEPS alias for back-compat.
 */
export const CLI_DEPLOY_STEPS: GuideStep[] = [
  {
    title: '1. Start from a sample agent',
    body:
      `Copy one of the bundled sample teams under \`${SAMPLE_AGENTS_REPO_PATH}\` ` +
      '(e.g. `ai-team-strands-balanced`). Each team is five per-position agents ' +
      '(`ai-gk`, `ai-def`, `ai-mid`, `ai-fwd1`, `ai-fwd2`) — one per player id 0–4, ' +
      'where id 0 is always the goalkeeper. Edit each agent\'s `src/main.py` system ' +
      'prompt and behaviour to your taste.',
  },
  {
    title: '2. Install the tooling',
    body:
      'Install the AgentCore CLI and CDK (`npm install -g @aws/agentcore aws-cdk`) and ' +
      '[uv](https://docs.astral.sh/uv/). Configure AWS credentials and run a one-time ' +
      '`cdk bootstrap aws://<account-id>/<region>`.',
  },
  {
    title: '3. Deploy all 5 agents',
    body:
      'From your team directory run `AWS_DEFAULT_REGION=us-east-1 python deploy_all.py`. ' +
      'This packages each agent (injecting the shared `lib/`), then runs `agentcore deploy` ' +
      'to create all five Bedrock AgentCore runtimes in one CDK deployment.',
  },
  {
    title: '4. Copy the 5 runtime ARNs',
    body:
      'After deployment, each agent has a runtime ARN of the form ' +
      '`arn:aws:bedrock-agentcore:<region>:<account>:runtime/<name>`. Collect all five.',
  },
  {
    title: '5. Paste ARNs into your team slots',
    body:
      'On your Team page, paste each ARN into its player slot (GK = slot 0). Use ' +
      '“Test” on each slot to run a fitness check (confirms the ARN is reachable and ' +
      'returns a parseable command). Once all 5 slots pass, your team is playable.',
  },
];

/** Back-compat alias (existing imports/tests reference DEPLOY_STEPS). */
export const DEPLOY_STEPS: GuideStep[] = CLI_DEPLOY_STEPS;

/**
 * Harness path — the workshop's hosted, in-browser environment. No local
 * install: everything (sample agents, AWS credentials, agentcore CLI, uv) is
 * NO-CODE path. AgentCore Harness is a managed agent loop configured in the
 * Amazon Bedrock console (clickops) — no deploy script, no code. You create one
 * harness agent per player by declaring a model + instructions (system prompt)
 * + tools; AgentCore runs it. Each agent still gets a runtime ARN you paste
 * into its slot. Mirrors the "Harness" tab of the official AWS workshop
 * (catalog.workshops.aws/agentic-football). The CLI tab is the alternative for
 * people who prefer to write and deploy their own code.
 */
export const HARNESS_DEPLOY_STEPS: GuideStep[] = [
  {
    title: '1. Open AgentCore in the console',
    body:
      'In the AWS Console go to Amazon Bedrock → AgentCore. The Harness is the ' +
      'no-code path: you configure each agent in the console instead of writing ' +
      'and deploying code. (No CLI, no deploy script, no local setup.)',
  },
  {
    title: '2. Create a harness agent for a player',
    body:
      'Create a new AgentCore Harness agent for the first player (start with the ' +
      'goalkeeper, player 0). In the console you declare three things: the model ' +
      'it uses, the instructions (its system prompt), and any tools it can call. ' +
      'AgentCore provides the environment, compute, memory, identity and ' +
      'observability — there’s nothing to deploy.',
  },
  {
    title: '3. Write that player’s instructions',
    body:
      'Give the agent a position-specific system prompt (what a goalkeeper should ' +
      'do, how to read the game state, what commands to return). Changing the ' +
      'model or the prompt later is just a config edit in the console — not a code ' +
      'change. Save the agent.',
  },
  {
    title: '4. Repeat for all 5 players',
    body:
      'Create a harness agent for each of the 5 players (GK, DEF, MID, FWD1, FWD2), ' +
      'each with its own role-specific instructions. You’ll end up with five ' +
      'configured agents, one per position.',
  },
  {
    title: '5. Copy each agent’s ARN and register it',
    body:
      'For each agent, copy its runtime ARN from the AgentCore console ' +
      '(`arn:aws:bedrock-agentcore:<region>:<account>:runtime/<name>`). Back on ' +
      'your Team page, paste each ARN into its player slot (GK = slot 0) and press ' +
      '“Test”. Once all 5 slots pass, your team is ready to play.',
  },
];

export const IO_CONTRACT_NOTES: string[] = [
  'Your agent is invoked once per player per decision tick.',
  'It receives the gameState payload above and controls only the player id in `myPlayers`.',
  'It must reply with a JSON array of commands: ' +
    '`[{"commandType","playerId","parameters","duration"}]`.',
  '`duration: 0` is one-shot (this tick only); `duration > 0` is maintained for that many ticks.',
  'A malformed, empty, or timed-out reply makes the player hold its last command — it never ' +
    'aborts the match.',
];

/** The official AWS workshop for building Agentic Football agents. */
export const WORKSHOP_URL = 'https://catalog.workshops.aws/agentic-football/en-US';
export const WORKSHOP_LABEL = 'AWS Agentic Football workshop';

export const COMMAND_SUMMARY: { commandType: string; parameters: string }[] = [
  { commandType: 'MOVE_TO', parameters: 'target_x, target_y, sprint' },
  { commandType: 'FOLLOW_PLAYER', parameters: 'target_player_id, target_team, distance' },
  { commandType: 'SHOOT', parameters: 'aim_location (TL/TR/BL/BR/CENTER), power (0..1)' },
  { commandType: 'PASS', parameters: 'target_player_id, type (GROUND/AERIAL/THROUGH)' },
  { commandType: 'GK_DISTRIBUTE', parameters: 'target_player_id, method (THROW/KICK)' },
  { commandType: 'PRESS_BALL', parameters: 'intensity (0..1)' },
  { commandType: 'MARK', parameters: 'target_player_id, tightness (LOOSE/TIGHT)' },
  { commandType: 'INTERCEPT', parameters: 'aggressive (bool)' },
  { commandType: 'SLIDE_TACKLE', parameters: 'target_player_id, sprint, distance' },
  { commandType: 'SET_STANCE', parameters: 'stance (0=Balanced, 1=Attack, 2=Defend)' },
  { commandType: 'CLEAR_OVERRIDE', parameters: '(none)' },
  { commandType: 'RESET', parameters: '(none)' },
];

/** The route the guide is served at, and the label used in nav/links. */
export const GUIDE_ROUTE = '/deploy-agents';
export const GUIDE_TITLE = 'Deploy your agents';

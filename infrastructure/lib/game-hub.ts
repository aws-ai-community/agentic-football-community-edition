/**
 * Task 8.2 / G2 — the Game Hub: an ON-DEMAND ($0-idle) Fargate task per match,
 * fronted by CloudFront with a Lambda@Edge dynamic-origin resolver. Hosts the
 * WebSocket hub the Unity (Track B) client connects to for replay viewing.
 *
 * Why this shape (see lambda/hub/TRANSPORT.md + the G2 research):
 *  - The Unity client needs a raw binary WebSocket with a custom subprotocol and
 *    a stateful handshake — API Gateway WebSocket can't carry it (binary frames
 *    are rejected). CloudFront relays a raw WebSocket to a custom origin intact.
 *  - CloudFront's own `*.cloudfront.net` cert gives **trust-free `wss://`** — no
 *    domain, no ACM cert, no self-signed trust step.
 *  - A standing NLB/ALB would cost ~$16/mo idle. Instead the hub task is launched
 *    per match (ecs RunTask, by the practice-match Lambda) and self-terminates
 *    when idle, so idle cost ≈ $0. The task's ephemeral public IP is published to
 *    `af-hub-endpoints`; a Lambda@Edge origin-request function reads it and points
 *    CloudFront at the right task per connection — no slow distribution updates.
 *
 * This construct creates: the endpoints table, the ECS cluster + task definition
 * (no service — RunTask on demand), the Lambda@Edge resolver, and a CloudFront
 * distribution whose default behavior forwards the WebSocket upgrade to the
 * dynamically-resolved origin. It returns the wiring the launcher Lambda needs.
 */

import * as cdk from 'aws-cdk-lib';
import * as ec2 from 'aws-cdk-lib/aws-ec2';
import * as ecs from 'aws-cdk-lib/aws-ecs';
import * as ecrAssets from 'aws-cdk-lib/aws-ecr-assets';
import * as logs from 'aws-cdk-lib/aws-logs';
import * as s3 from 'aws-cdk-lib/aws-s3';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as lambdaNodejs from 'aws-cdk-lib/aws-lambda-nodejs';
import * as events from 'aws-cdk-lib/aws-events';
import * as targets from 'aws-cdk-lib/aws-events-targets';
import * as cloudfront from 'aws-cdk-lib/aws-cloudfront';
import * as origins from 'aws-cdk-lib/aws-cloudfront-origins';
import * as path from 'path';
import { Construct } from 'constructs';

export interface GameHubProps {
  frameStreamBucket: s3.Bucket;
  matchesTable: dynamodb.Table;
  // The hub task now runs the match SIMULATION co-located with the WebSocket
  // server, so it needs the full spec source + persistence surface the old Match
  // Runner Lambda had: the session (match spec + status), the user's team +
  // agents, the bot opponent, and standings.
  sessionsTable: dynamodb.Table;
  teamsTable: dynamodb.Table;
  agentsTable: dynamodb.Table;
  botTeamsTable: dynamodb.Table;
  standingsTable: dynamodb.Table;
  /** Kept for compatibility (default 300s); the post-match exit uses postMatchGraceSeconds. */
  idleTimeoutSeconds?: number;
  /** Hub exits this long after the last match finished / last in-play join (default 600s). */
  postMatchGraceSeconds?: number;
  /**
   * After this long the hub drains: refuses new matches, lets matches in play
   * finish, then exits (default 3600s).
   */
  maxTaskLifetimeSeconds?: number;
  /** A match in play longer than this is stuck and may be ended (default 1200s). */
  maxMatchDurationSeconds?: number;
  /** EventBridge schedule expression for the reaper Lambda (default `rate(1 hour)`). */
  reaperSchedule?: string;
  /** Hub exits if no match join arrives within this long of starting (default 600s). */
  startupTimeoutSeconds?: number;
}

export interface GameHub {
  /** wss:// base the SPA points the Unity viewer at (wss://<dist>.cloudfront.net). */
  hubUrl: string;
  endpointsTable: dynamodb.Table;
  cluster: ecs.Cluster;
  taskDefinition: ecs.FargateTaskDefinition;
  containerName: string;
  /** Public subnet IDs + SG the launcher passes to RunTask. */
  subnetIds: string[];
  securityGroupId: string;
  distribution: cloudfront.Distribution;
  /** Grant + env helper: wire the launcher Lambda to RunTask this hub. */
  grantLaunch(fn: lambda.Function): void;
}

// The Lambda@Edge resolver inlines this table name (it has no env vars), so the
// CDK table MUST use the same fixed name.
const ENDPOINTS_TABLE_NAME = 'af-hub-endpoints';
const HUB_PORT = 8765;
const DEFAULT_IDLE_TIMEOUT_S = 300;
const DEFAULT_STARTUP_TIMEOUT_S = 600;
const DEFAULT_POST_MATCH_GRACE_S = 600;
const DEFAULT_MAX_TASK_LIFETIME_S = 3600;
const DEFAULT_MAX_MATCH_DURATION_S = 1200;
const DEFAULT_REAPER_SCHEDULE = 'rate(1 hour)';
const HUB_CONTAINER = 'hub';

export function createGameHub(scope: Construct, props: GameHubProps): GameHub {
  const {
    frameStreamBucket, matchesTable, sessionsTable, teamsTable,
    agentsTable, botTeamsTable, standingsTable,
  } = props;

  const idleS = props.idleTimeoutSeconds ?? DEFAULT_IDLE_TIMEOUT_S;
  const startupS = props.startupTimeoutSeconds ?? DEFAULT_STARTUP_TIMEOUT_S;
  const graceS = props.postMatchGraceSeconds ?? DEFAULT_POST_MATCH_GRACE_S;
  const lifetimeS = props.maxTaskLifetimeSeconds ?? DEFAULT_MAX_TASK_LIFETIME_S;
  const maxMatchS = props.maxMatchDurationSeconds ?? DEFAULT_MAX_MATCH_DURATION_S;
  const reaperSchedule = props.reaperSchedule ?? DEFAULT_REAPER_SCHEDULE;

  // ---- endpoints table (edge IP lookup; TTL cleans up stale rows) ---------
  const endpointsTable = new dynamodb.Table(scope, 'HubEndpointsTable', {
    tableName: ENDPOINTS_TABLE_NAME,
    partitionKey: { name: 'match_id', type: dynamodb.AttributeType.STRING },
    billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
    timeToLiveAttribute: 'expires_at',
    removalPolicy: cdk.RemovalPolicy.DESTROY,
  });

  // ---- VPC: public subnets only, NO NAT (cost). On-demand tasks get a public
  //      IP so the edge can reach them and they can reach S3/DynamoDB. ---------
  const vpc = new ec2.Vpc(scope, 'GameHubVpc', {
    maxAzs: 2,
    natGateways: 0,
    subnetConfiguration: [
      { name: 'public', subnetType: ec2.SubnetType.PUBLIC, cidrMask: 24 },
    ],
  });

  const cluster = new ecs.Cluster(scope, 'GameHubCluster', {
    clusterName: 'af-game-hub',
    vpc,
  });

  // Security group: allow inbound on the hub port from anywhere (CloudFront
  // origin-fetches come from AWS edge IPs; the task holds no secrets and serves
  // only public replay frames).
  const hubSg = new ec2.SecurityGroup(scope, 'GameHubTaskSg', {
    vpc,
    description: 'Agentic Football Game Hub task - inbound WS from CloudFront',
    allowAllOutbound: true,
  });
  hubSg.addIngressRule(ec2.Peer.anyIpv4(), ec2.Port.tcp(HUB_PORT), 'WS from CloudFront edge');

  // ---- on-demand Fargate task definition (NO service — RunTask per match) --
  // The task runs the match simulation (physics + a 10-agent fan-out every 2s)
  // co-located with the WebSocket server. The fan-out is NOT purely latency-
  // bound: fanning out 10 concurrent TLS invokes + draining+parsing 10 SSE
  // streams under Python's GIL is CPU-heavy for the ~1s it runs, and a single
  // hub can host several matches at once (10 agents each). At 0.5 vCPU the
  // concurrent decode contended so hard that even WARM ~1s invokes blew past the
  // 2s decision budget → every player held its command → frozen match. 2 vCPU /
  // 4 GB gives the fan-out real parallelism so a 10-wide round completes well
  // inside 2s, with headroom for a couple of concurrent matches.
  const taskDef = new ecs.FargateTaskDefinition(scope, 'GameHubTaskDef', {
    cpu: 2048,            // 2 vCPU
    memoryLimitMiB: 4096, // 4 GB
    family: 'af-game-hub',
  });
  // The hub now runs the simulation, so it needs the full read/write surface the
  // old Match Runner Lambda had, plus the endpoint-registration + ENI lookup.
  frameStreamBucket.grantReadWrite(taskDef.taskRole);    // read replay + WRITE frames/raw-replies
  matchesTable.grantReadWriteData(taskDef.taskRole);     // read + WRITE the match record
  sessionsTable.grantReadWriteData(taskDef.taskRole);    // read spec by match_id + WRITE status
  teamsTable.grantReadData(taskDef.taskRole);            // HOME team metadata
  agentsTable.grantReadData(taskDef.taskRole);           // HOME agent slots (ARNs + roster)
  botTeamsTable.grantReadData(taskDef.taskRole);         // AWAY bot opponent (ARNs)
  standingsTable.grantReadWriteData(taskDef.taskRole);   // tournament standings recompute
  endpointsTable.grantWriteData(taskDef.taskRole);       // register own IP + conditional delete on exit
  // Invoke the players' + bot's AgentCore runtimes each tick (both teams).
  taskDef.taskRole.addToPrincipalPolicy(new iam.PolicyStatement({
    effect: iam.Effect.ALLOW,
    actions: ['bedrock-agentcore:InvokeAgentRuntime'],
    resources: ['*'],
  }));
  // The task self-discovers its PUBLIC IP by describing its own ENI: the ECS
  // task metadata endpoint only exposes the PRIVATE IP, so the public IP must be
  // resolved via EC2 (filter by the private IP). Describe* is read-only and not
  // resource-scopable, so it's granted on `*` (standard for ENI lookups).
  taskDef.taskRole.addToPrincipalPolicy(new iam.PolicyStatement({
    effect: iam.Effect.ALLOW,
    actions: ['ec2:DescribeNetworkInterfaces'],
    resources: ['*'],
  }));

  // Build the hub image from the repo's `lambda/` tree (engine + hub + runner)
  // via Dockerfile.hub, so the co-located sim imports resolve exactly like the
  // Lambda functions. (Replaces the old infrastructure/game-hub/ build dir.)
  const image = new ecrAssets.DockerImageAsset(scope, 'GameHubImage', {
    directory: path.join(__dirname, '../../lambda'),
    file: 'Dockerfile.hub',
  });
  const container = taskDef.addContainer(HUB_CONTAINER, {
    image: ecs.ContainerImage.fromDockerImageAsset(image),
    logging: ecs.LogDrivers.awsLogs({
      streamPrefix: 'af-game-hub',
      logRetention: logs.RetentionDays.ONE_WEEK,
    }),
    environment: {
      PORT: String(HUB_PORT),
      HUB_MODE: 'live',                 // run the simulation co-located + stream it
      FRAME_BUCKET: frameStreamBucket.bucketName,
      MATCHES_TABLE: matchesTable.tableName,
      SESSIONS_TABLE: sessionsTable.tableName,
      TEAMS_TABLE: teamsTable.tableName,
      AGENTS_TABLE: agentsTable.tableName,
      BOT_TEAMS_TABLE: botTeamsTable.tableName,
      STANDINGS_TABLE: standingsTable.tableName,
      HUB_ENDPOINTS_TABLE: endpointsTable.tableName,
      // Auto-shutdown (standalone RunTask: when the process exits the task stops
      // and ECS does NOT restart it). A match in play is never ended (except one
      // stuck past MAX_MATCH_DURATION_S). After the last match the hub exits
      // POST_MATCH_GRACE_S later, whatever viewers are connected. At
      // MAX_TASK_LIFETIME_S it drains: no new matches, exits once idle.
      // STARTUP_TIMEOUT_S covers a hub that gets no join.
      IDLE_TIMEOUT_S: String(idleS),
      STARTUP_TIMEOUT_S: String(startupS),
      POST_MATCH_GRACE_S: String(graceS),
      MAX_TASK_LIFETIME_S: String(lifetimeS),
      MAX_MATCH_DURATION_S: String(maxMatchS),
    },
  });
  container.addPortMappings({ containerPort: HUB_PORT });

  // ---- Reaper: scheduled safety net behind the hub's own shutdown rules -----
  // Stops a hub task that hung / crashed / over-ran (never one with a match in
  // play unless that match is stuck) and removes stale endpoint rows.
  const reaperFn = new lambda.Function(scope, 'GameHubReaper', {
    functionName: 'af-game-hub-reaper',
    runtime: lambda.Runtime.PYTHON_3_12,
    handler: 'hub_reaper.index.handler',
    code: lambda.Code.fromAsset(path.join(__dirname, '../../lambda'), {
      exclude: ['**/*.ts', 'node_modules', '**/tests/**', '**/__pycache__/**'],
    }),
    timeout: cdk.Duration.seconds(60),
    memorySize: 128,
    environment: {
      HUB_CLUSTER_ARN: cluster.clusterArn,
      HUB_ENDPOINTS_TABLE: endpointsTable.tableName,
      POST_MATCH_GRACE_S: String(graceS),
      MAX_TASK_LIFETIME_S: String(lifetimeS),
      MAX_MATCH_DURATION_S: String(maxMatchS),
      STARTUP_TIMEOUT_S: String(startupS),
    },
  });
  // ListTasks cannot be scoped to a resource; restrict it to this cluster by condition.
  reaperFn.addToRolePolicy(new iam.PolicyStatement({
    actions: ['ecs:ListTasks'],
    resources: ['*'],
    conditions: { ArnEquals: { 'ecs:cluster': cluster.clusterArn } },
  }));
  reaperFn.addToRolePolicy(new iam.PolicyStatement({
    actions: ['ecs:DescribeTasks', 'ecs:StopTask'],
    resources: [`arn:${cdk.Aws.PARTITION}:ecs:${cdk.Aws.REGION}:${cdk.Aws.ACCOUNT_ID}:task/${cluster.clusterName}/*`],
  }));
  reaperFn.addToRolePolicy(new iam.PolicyStatement({
    actions: ['dynamodb:Scan', 'dynamodb:DeleteItem'],
    resources: [endpointsTable.tableArn],
  }));
  new events.Rule(scope, 'GameHubReaperSchedule', {
    ruleName: 'af-game-hub-reaper-schedule',
    description: 'Safety net: stop Game Hub tasks left running with no match in play',
    schedule: events.Schedule.expression(reaperSchedule),
    targets: [new targets.LambdaFunction(reaperFn)],
  });

  // ---- Lambda@Edge origin resolver (must be us-east-1; versioned) ----------
  const edgeFn = new lambdaNodejs.NodejsFunction(scope, 'HubOriginResolver', {
    functionName: 'af-hub-origin-resolver',
    runtime: lambda.Runtime.NODEJS_22_X,
    entry: path.join(__dirname, '../../lambda/edge-hub-origin/index.js'),
    handler: 'handler',
    timeout: cdk.Duration.seconds(5),
    memorySize: 128,
    bundling: {
      minify: true,
      // CRITICAL for Lambda@Edge: BUNDLE the AWS SDK into the function.
      // NodejsFunction defaults to treating `@aws-sdk/*` as *external* (the
      // standard Lambda runtime provides it) — but the Lambda@Edge runtime does
      // NOT reliably provide the v3 SDK, so an external `require("@aws-sdk/...")`
      // throws at module load. The handler then never runs (no logs are even
      // created), CloudFront falls back to the placeholder `*.invalid` origin,
      // and every viewer gets a 502 "couldn't resolve the origin domain name"
      // → the Unity client sits forever on "Waiting for server". Forcing an
      // empty externalModules bundles the SDK so the function is self-contained.
      externalModules: [],
    },
  });
  // Lambda@Edge can't use an execution-role env; grant it read on the endpoints
  // table by ARN (the function code inlines the region + table name).
  endpointsTable.grantReadData(edgeFn);

  // ---- CloudFront distribution: WS passthrough to the dynamic origin -------
  // A placeholder origin is required at config time; the Lambda@Edge
  // origin-request function overrides it per request to the live task's public
  // DNS name. CRITICAL: the placeholder MUST be a REAL, DNS-RESOLVABLE domain.
  // CloudFront resolves the *configured* origin's DNS **before** it invokes the
  // origin-request function — if that DNS lookup fails, CloudFront returns 502
  // "couldn't resolve the origin domain name" and the function NEVER RUNS (no
  // edge logs are even created). A `.invalid` TLD can never resolve, so it broke
  // the whole hub: every viewer got a 502 and the Unity client hung on "Waiting
  // for server". `example.com` is an IANA-reserved, always-resolvable domain —
  // its content is irrelevant because the edge function replaces it every time.
  const placeholderOrigin = new origins.HttpOrigin('example.com', {
    protocolPolicy: cloudfront.OriginProtocolPolicy.HTTP_ONLY,
    httpPort: HUB_PORT,
  });

  const distribution = new cloudfront.Distribution(scope, 'GameHubDistribution', {
    comment: 'Agentic Football Game Hub (on-demand Fargate via Lambda@Edge)',
    defaultBehavior: {
      origin: placeholderOrigin,
      viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
      allowedMethods: cloudfront.AllowedMethods.ALLOW_ALL,
      cachePolicy: cloudfront.CachePolicy.CACHING_DISABLED,
      // AllViewer forwards all viewer headers (incl. Sec-WebSocket-Key/Version/
      // Protocol + Host) to the origin — required for the WebSocket upgrade.
      originRequestPolicy: cloudfront.OriginRequestPolicy.ALL_VIEWER,
      edgeLambdas: [{
        eventType: cloudfront.LambdaEdgeEventType.ORIGIN_REQUEST,
        functionVersion: edgeFn.currentVersion,
      }],
    },
  });

  const hubUrl = `wss://${distribution.distributionDomainName}`;

  const subnetIds = vpc.publicSubnets.map((s) => s.subnetId);

  return {
    hubUrl,
    endpointsTable,
    cluster,
    taskDefinition: taskDef,
    containerName: HUB_CONTAINER,
    subnetIds,
    securityGroupId: hubSg.securityGroupId,
    distribution,
    grantLaunch(fn: lambda.Function) {
      // Permit the launcher to RunTask the hub and pass its roles.
      fn.addToRolePolicy(new iam.PolicyStatement({
        actions: ['ecs:RunTask'],
        resources: [taskDef.taskDefinitionArn],
        conditions: { ArnEquals: { 'ecs:cluster': cluster.clusterArn } },
      }));
      fn.addToRolePolicy(new iam.PolicyStatement({
        actions: ['iam:PassRole'],
        resources: [taskDef.taskRole.roleArn, taskDef.executionRole!.roleArn],
      }));
      // ListTasks has no resource-level scoping; grant on the cluster (via the
      // request). Used to avoid launching a 2nd shared hub while one is booting.
      fn.addToRolePolicy(new iam.PolicyStatement({
        actions: ['ecs:ListTasks'],
        resources: ['*'],
        conditions: { ArnEquals: { 'ecs:cluster': cluster.clusterArn } },
      }));
      endpointsTable.grantReadData(fn);   // idempotent-launch check
    },
  };
}

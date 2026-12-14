import * as cdk from 'aws-cdk-lib';
import * as cognito from 'aws-cdk-lib/aws-cognito';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as lambdaNodejs from 'aws-cdk-lib/aws-lambda-nodejs';
import * as apigateway from 'aws-cdk-lib/aws-apigateway';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as cr from 'aws-cdk-lib/custom-resources';
import * as s3 from 'aws-cdk-lib/aws-s3';
import * as s3deploy from 'aws-cdk-lib/aws-s3-deployment';
import * as cf from 'aws-cdk-lib/aws-cloudfront';
import * as origins from 'aws-cdk-lib/aws-cloudfront-origins';
import * as path from 'path';
import * as fs from 'fs';
import { execSync } from 'child_process';
import { Construct } from 'constructs';
import { copyDirRecursive } from './utils';
import { createBotRuntimes } from './bot-runtimes';
import { createDataLayer } from './data-layer';
import { createGameHub } from './game-hub';
import { createAvatarLayer } from './avatar-layer';

export interface CdkStackProps extends cdk.StackProps {
  /** 'fetch' (default): download the Unity build at deploy time. 'local': upload .unity-build/wasm. */
  unityBuildSource?: 'fetch' | 'local';
  /** Where the deploy-time fetch downloads the Unity build from (a mirror, for example). */
  unityBuildSourceUrl?: string;
  /** Change to re-fetch the build; unchanged, routine deploys leave it alone. */
  unityBuildVersion?: string;
}

function ctxNum(scope: Construct, key: string): number | undefined {
  const v = scope.node.tryGetContext(key);
  return v === undefined || v === '' ? undefined : Number(v);
}

export class CdkStack extends cdk.Stack {
  public readonly userPool: cognito.UserPool;
  public readonly userPoolClient: cognito.UserPoolClient;

  constructor(scope: Construct, id: string, props?: CdkStackProps) {
    super(scope, id, props);

    // ========================================================================
    // Cognito (auth)
    // ========================================================================

    // Cognito User Pool with password policy and self-sign-up disabled
    this.userPool = new cognito.UserPool(this, 'UserPool', {
      userPoolName: 'af-user-pool',
      selfSignUpEnabled: false,
      signInAliases: {
        email: true,
      },
      passwordPolicy: {
        minLength: 8,
        requireUppercase: true,
        requireLowercase: true,
        requireDigits: true,
        requireSymbols: true,
      },
      accountRecovery: cognito.AccountRecovery.EMAIL_ONLY,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });

    // User Pool App Client with SRP auth flow and no client secret
    this.userPoolClient = this.userPool.addClient('AppClient', {
      userPoolClientName: 'af-app-client',
      authFlows: {
        userSrp: true,
      },
      generateSecret: false,
    });

    // Admin group in the User Pool
    new cognito.CfnUserPoolGroup(this, 'AdminGroup', {
      userPoolId: this.userPool.userPoolId,
      groupName: 'admin',
      description: 'Administrator group with full access',
    });

    // ========================================================================
    // DynamoDB
    // ========================================================================

    // DynamoDB UserProfiles table
    const userProfilesTable = new dynamodb.Table(this, 'UserProfilesTable', {
      tableName: 'af-user-profiles',
      partitionKey: { name: 'userId', type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });

    // Football data layer (Task 5.1): af-teams / af-agents / af-matches /
    // af-match-frames / af-tournaments / af-standings / af-sessions + the S3
    // frame-stream bucket. See lib/data-layer.ts.
    const data = createDataLayer(this);

    // ========================================================================
    // Bot teams: 15 AgentCore runtimes (3 teams x 5) — Task 4.2
    // ------------------------------------------------------------------------
    // The 3 bundled bot teams (balanced / aggressive / defensive), each 5
    // per-position agents, are built (agent src/ + shared lib/, OTEL off) and
    // deployed as 15 AWS::BedrockAgentCore::Runtime resources at stack deploy,
    // then registered as selectable AI opponents. Build specs come from
    // infrastructure/bot-teams.generated.json (lambda/bots/generate.py).
    // ========================================================================

    // IAM Role for AgentCore Runtime instances (assumed by the runtime itself)
    const agentCoreRuntimeRole = new iam.Role(this, 'AgentCoreRuntimeRole', {
      roleName: 'af-agentcore-runtime-role',
      assumedBy: new iam.ServicePrincipal('bedrock-agentcore.amazonaws.com'),
      description: 'IAM role assumed by AgentCore Runtime instances',
    });

    agentCoreRuntimeRole.addToPolicy(new iam.PolicyStatement({
      effect: iam.Effect.ALLOW,
      actions: ['bedrock:InvokeModel', 'bedrock:InvokeModelWithResponseStream'],
      resources: ['*'],
    }));
    agentCoreRuntimeRole.addToPolicy(new iam.PolicyStatement({
      effect: iam.Effect.ALLOW,
      actions: ['bedrock-agentcore:InvokeAgentRuntime'],
      resources: ['*'],
    }));
    agentCoreRuntimeRole.addToPolicy(new iam.PolicyStatement({
      effect: iam.Effect.ALLOW,
      actions: ['logs:CreateLogGroup', 'logs:CreateLogStream', 'logs:PutLogEvents'],
      resources: ['*'],
    }));
    agentCoreRuntimeRole.addToPolicy(new iam.PolicyStatement({
      effect: iam.Effect.ALLOW,
      actions: ['ecr:GetAuthorizationToken', 'ecr:BatchGetImage', 'ecr:GetDownloadUrlForLayer'],
      resources: ['*'],
    }));

    // Build + deploy all 15 bot runtimes (one agent image per player, OTEL off)
    // and register the 3 bot teams as selectable AI opponents (bot-runtimes.ts).
    const { runtimes: botRuntimes, botTeamsTable } = createBotRuntimes(
      this,
      agentCoreRuntimeRole,
    );

    // ========================================================================
    // Game Hub (Task 8.2 / G2) — ON-DEMAND Fargate per match, fronted by
    // CloudFront + a Lambda@Edge dynamic-origin resolver (trust-free wss:// on
    // *.cloudfront.net, ~$0 idle). The task runs the match SIMULATION
    // co-located with the WebSocket server and streams it in near-realtime, so
    // it's given the full spec/persistence surface (sessions/teams/agents/bot-
    // teams/standings). The image is built from the repo's lambda/ tree
    // (Dockerfile.hub). Placed AFTER the bot runtimes so botTeamsTable exists.
    // ========================================================================
    const gameHub = createGameHub(this, {
      frameStreamBucket: data.frameStreamBucket,
      matchesTable: data.matchesTable,
      sessionsTable: data.sessionsTable,
      teamsTable: data.teamsTable,
      agentsTable: data.agentsTable,
      botTeamsTable,
      standingsTable: data.standingsTable,
      // Auto-shutdown settings (CDK context via `-c key=value`; defaults in game-hub.ts).
      idleTimeoutSeconds: ctxNum(this, 'idleTimeoutSeconds'),
      startupTimeoutSeconds: ctxNum(this, 'startupTimeoutSeconds'),
      postMatchGraceSeconds: ctxNum(this, 'postMatchGraceSeconds'),
      maxTaskLifetimeSeconds: ctxNum(this, 'maxTaskLifetimeSeconds'),
      maxMatchDurationSeconds: ctxNum(this, 'maxMatchDurationSeconds'),
      reaperSchedule: this.node.tryGetContext('reaperSchedule'),
    });

    // ========================================================================
    // Profile API (API Gateway REST -> Lambda -> DynamoDB)
    // ========================================================================

    // Profile API Lambda function (TypeScript bundled with esbuild)
    const profileLambda = new lambdaNodejs.NodejsFunction(this, 'ProfileApiLambda', {
      functionName: 'af-community-profile-api',
      runtime: lambda.Runtime.NODEJS_22_X,
      entry: path.join(__dirname, '../../lambda/profile-api/index.ts'),
      handler: 'handler',
      environment: {
        USER_PROFILES_TABLE: userProfilesTable.tableName,
      },
      timeout: cdk.Duration.seconds(30),
      bundling: {
        minify: true,
        sourceMap: true,
      },
    });

    // Grant Profile Lambda read/write access to the UserProfiles table
    userProfilesTable.grantReadWriteData(profileLambda);

    // API Gateway REST API with stage name 'api'
    // Resources are /v1/profile so full path through CloudFront is /api/v1/profile
    const api = new apigateway.RestApi(this, 'ProfileApi', {
      restApiName: 'af-community-profile-api',
      description: 'API Gateway for Agentic Football Community Edition profile management',
      deploy: true,
      cloudWatchRole: false,  // Prevent auto-created CW role that gets orphaned on stack destroy
      deployOptions: {
        stageName: 'api',
      },
      disableExecuteApiEndpoint: false,
      defaultCorsPreflightOptions: {
        allowOrigins: apigateway.Cors.ALL_ORIGINS,
        allowMethods: apigateway.Cors.ALL_METHODS,
        allowHeaders: ['Content-Type', 'Authorization'],
      },
    });

    // Suppress the auto-generated API Gateway endpoint output
    // (API is accessed via CloudFront, not directly)
    api.node.tryRemoveChild('Endpoint');

    // Cognito User Pool authorizer for API Gateway
    const cognitoAuthorizer = new apigateway.CognitoUserPoolsAuthorizer(this, 'CognitoAuthorizer', {
      cognitoUserPools: [this.userPool],
      authorizerName: 'af-cognito-authorizer',
    });

    // /v1/profile resource (accessed via CloudFront as /api/v1/profile)
    const v1Resource = api.root.addResource('v1');
    const profileResource = v1Resource.addResource('profile');

    const profileIntegration = new apigateway.LambdaIntegration(profileLambda);

    profileResource.addMethod('GET', profileIntegration, {
      authorizer: cognitoAuthorizer,
      authorizationType: apigateway.AuthorizationType.COGNITO,
    });

    profileResource.addMethod('PUT', profileIntegration, {
      authorizer: cognitoAuthorizer,
      authorizationType: apigateway.AuthorizationType.COGNITO,
    });

    // ========================================================================
    // Player/admin session auth (Task 6.2 + G1) — one dual-mode REQUEST
    // authorizer shared by all player-facing routes. It accepts EITHER a
    // team-code HMAC session token (player) OR a Cognito id token (admin), and
    // injects a uniform principal context (owner_id/team_id/is_admin/groups)
    // that the handlers read via getPrincipal. Defined here so the player
    // routes below can attach it.
    // ========================================================================

    const sessionSecret = new cdk.aws_secretsmanager.Secret(this, 'PlayerSessionSecret', {
      secretName: 'af-player-session-secret',
      description: 'HMAC signing secret for team-code player session tokens',
      generateSecretString: { passwordLength: 48, excludePunctuation: true },
    });

    const playerAuthLambda = new lambdaNodejs.NodejsFunction(this, 'PlayerAuthorizerLambda', {
      functionName: 'af-community-player-authorizer',
      runtime: lambda.Runtime.NODEJS_22_X,
      entry: path.join(__dirname, '../../lambda/authorizer/index.ts'),
      handler: 'handler',
      timeout: cdk.Duration.seconds(10),
      environment: {
        SESSION_SECRET: sessionSecret.secretValue.unsafeUnwrap(),
        // Dual-mode (G1): also accept Cognito id tokens so admins use the same
        // player-facing routes. Verified against the User Pool JWKS.
        USER_POOL_ID: this.userPool.userPoolId,
        USER_POOL_CLIENT_ID: this.userPoolClient.userPoolClientId,
      },
      bundling: { minify: true, sourceMap: true },
    });
    const playerAuthorizer = new apigateway.RequestAuthorizer(this, 'PlayerAuthorizer', {
      handler: playerAuthLambda,
      identitySources: [apigateway.IdentitySource.header('Authorization')],
      authorizerName: 'af-team-code-authorizer',
      resultsCacheTtl: cdk.Duration.minutes(5),
    });
    // Options for player-facing routes: the dual-mode custom authorizer.
    const playerAuthOpts = {
      authorizer: playerAuthorizer,
      authorizationType: apigateway.AuthorizationType.CUSTOM,
    };

    // ========================================================================
    // Team & agent management API (Task 5.2 / 5.3)
    // ------------------------------------------------------------------------
    // /v1/teams, /v1/teams/mine, /v1/teams/{teamId}, /v1/agents,
    // /v1/agents/{agentId}, /v1/agents/{agentId}/test — one Lambda. Player-auth
    // via the dual-mode authorizer (team-code players + Cognito admins, G1).
    // ========================================================================

    const teamApiLambda = new lambdaNodejs.NodejsFunction(this, 'TeamApiLambda', {
      functionName: 'af-community-team-api',
      runtime: lambda.Runtime.NODEJS_22_X,
      entry: path.join(__dirname, '../../lambda/team-api/index.ts'),
      handler: 'handler',
      timeout: cdk.Duration.seconds(30),
      environment: {
        TEAMS_TABLE: data.teamsTable.tableName,
        AGENTS_TABLE: data.agentsTable.tableName,
        TEAMS_OWNER_INDEX: 'owner_id-index',
      },
      bundling: {
        minify: true,
        sourceMap: true,
        // The fitness test (aws-prober) dynamically imports the AgentCore
        // clients (control + data plane) and CloudWatch. These are NOT part of
        // the Lambda nodejs22.x managed SDK, so if esbuild leaves them external
        // the runtime import fails ("Cannot find module") and the probe reports
        // FAIL — UNREACHABLE (this was the real P2 cause — IAM was already
        // correct). Keep only the runtime-provided SDK clients external and let
        // esbuild BUNDLE the agentcore/cloudwatch clients from node_modules.
        externalModules: [
          '@aws-sdk/client-dynamodb',
          '@aws-sdk/lib-dynamodb',
          '@aws-sdk/client-cognito-identity-provider',
        ],
      },
    });
    data.teamsTable.grantReadWriteData(teamApiLambda);
    data.agentsTable.grantReadWriteData(teamApiLambda);
    // Fitness test (Task 5.3) invokes AgentCore runtimes + reads their status.
    // NOTE: all AgentCore actions — control-plane (GetAgentRuntime,
    // ListAgentRuntimeEndpoints) AND data-plane (InvokeAgentRuntime) — live
    // under the single IAM service prefix `bedrock-agentcore:`. There is no
    // `bedrock-agentcore-control:` IAM namespace; using it granted nothing, so
    // GetAgentRuntime was denied and every fitness test reported UNREACHABLE.
    teamApiLambda.addToRolePolicy(new iam.PolicyStatement({
      effect: iam.Effect.ALLOW,
      actions: [
        'bedrock-agentcore:InvokeAgentRuntime',
        'bedrock-agentcore:GetAgentRuntime',
        'bedrock-agentcore:ListAgentRuntimeEndpoints',
        // P3: read recent AgentCore usage metrics for the per-player panel.
        'cloudwatch:GetMetricData',
      ],
      resources: ['*'],
    }));

    const teamIntegration = new apigateway.LambdaIntegration(teamApiLambda);
    const authOpts = {
      authorizer: cognitoAuthorizer,
      authorizationType: apigateway.AuthorizationType.COGNITO,
    };

    // /v1/teams  (POST create)  + /v1/teams/mine (GET)  + /v1/teams/{teamId} (GET, PUT)
    // Player-facing: dual-mode authorizer (team-code players + Cognito admins, G1).
    const teamsResource = v1Resource.addResource('teams');
    teamsResource.addMethod('POST', teamIntegration, playerAuthOpts);
    teamsResource.addResource('mine').addMethod('GET', teamIntegration, playerAuthOpts);
    const teamByIdResource = teamsResource.addResource('{teamId}');
    teamByIdResource.addMethod('GET', teamIntegration, playerAuthOpts);
    teamByIdResource.addMethod('PUT', teamIntegration, playerAuthOpts);

    // /v1/agents (GET list) + /v1/agents/{agentId} (PUT) + /v1/agents/{agentId}/test (POST)
    const agentsResource = v1Resource.addResource('agents');
    agentsResource.addMethod('GET', teamIntegration, playerAuthOpts);
    const agentByIdResource = agentsResource.addResource('{agentId}');
    agentByIdResource.addMethod('PUT', teamIntegration, playerAuthOpts);
    agentByIdResource.addResource('test').addMethod('POST', teamIntegration, playerAuthOpts);
    // GET /v1/agents/{agentId}/metrics — recent AgentCore usage (P3)
    agentByIdResource.addResource('metrics').addMethod('GET', teamIntegration, playerAuthOpts);

    // ========================================================================
    // Admin API (Task 6.1) — tournament/admin mutations, gated to the Cognito
    // `admin` group by the handler (requireAdmin). Cognito-auth at the gateway;
    // group check in-Lambda.
    // ========================================================================

    const adminApiLambda = new lambdaNodejs.NodejsFunction(this, 'AdminApiLambda', {
      functionName: 'af-community-admin-api',
      runtime: lambda.Runtime.NODEJS_22_X,
      entry: path.join(__dirname, '../../lambda/admin-api/index.ts'),
      handler: 'handler',
      timeout: cdk.Duration.seconds(30),
      environment: {
        TOURNAMENTS_TABLE: data.tournamentsTable.tableName,
        TEAMS_TABLE: data.teamsTable.tableName,
        AGENTS_TABLE: data.agentsTable.tableName,
        TEAMS_TOURNAMENT_INDEX: 'tournament_id-index',
      },
      bundling: { minify: true, sourceMap: true },
    });
    data.tournamentsTable.grantReadWriteData(adminApiLambda);
    // team-code minting/listing (Task 10A.4) writes teams + agent slots.
    data.teamsTable.grantReadWriteData(adminApiLambda);
    data.agentsTable.grantWriteData(adminApiLambda);

    const adminIntegration = new apigateway.LambdaIntegration(adminApiLambda);
    // /v1/admin/tournaments (POST) + lifecycle + public-link (10.1) + team-codes (10A.4)
    const adminResource = v1Resource.addResource('admin');
    const adminTournaments = adminResource.addResource('tournaments');
    adminTournaments.addMethod('GET', adminIntegration, authOpts);   // list tournaments (admin dashboard)
    adminTournaments.addMethod('POST', adminIntegration, authOpts);
    const adminTournamentById = adminTournaments.addResource('{tournamentId}');
    adminTournamentById.addResource('status').addMethod('PUT', adminIntegration, authOpts);
    adminTournamentById.addResource('public-link').addMethod('POST', adminIntegration, authOpts);
    const adminTeamCodes = adminTournamentById.addResource('team-codes');
    adminTeamCodes.addMethod('POST', adminIntegration, authOpts);
    adminTeamCodes.addMethod('GET', adminIntegration, authOpts);

    // Admin standings management (A4) — list/void/correct results, Python so it
    // reuses the runner's standings.compute_standings (single source of truth).
    const adminStandingsLambda = new lambda.Function(this, 'AdminStandingsLambda', {
      functionName: 'af-community-admin-standings',
      runtime: lambda.Runtime.PYTHON_3_12,
      handler: 'admin_standings.index.handler',
      code: lambda.Code.fromAsset(path.join(__dirname, '../../lambda'), {
        exclude: ['**/*.ts', 'node_modules', '**/tests/**', '**/__pycache__/**'],
      }),
      timeout: cdk.Duration.seconds(30),
      memorySize: 256,
      environment: {
        MATCHES_TABLE: data.matchesTable.tableName,
        STANDINGS_TABLE: data.standingsTable.tableName,
        MATCHES_TOURNAMENT_INDEX: 'tournament_id-index',
      },
    });
    data.matchesTable.grantReadWriteData(adminStandingsLambda);
    data.standingsTable.grantReadWriteData(adminStandingsLambda);
    const adminStandingsIntegration = new apigateway.LambdaIntegration(adminStandingsLambda);
    // GET /v1/admin/tournaments/{tournamentId}/matches
    adminTournamentById.addResource('matches').addMethod('GET', adminStandingsIntegration, authOpts);
    // POST /v1/admin/matches/{matchId}/void|result
    const adminMatches = adminResource.addResource('matches').addResource('{matchId}');
    adminMatches.addResource('void').addMethod('POST', adminStandingsIntegration, authOpts);
    adminMatches.addResource('result').addMethod('POST', adminStandingsIntegration, authOpts);

    // ========================================================================
    // Team-code player auth (Task 6.2) — login + Lambda authorizer.
    // ------------------------------------------------------------------------
    // A player logs in with their team code to mint a short-lived HMAC session
    // token; the request authorizer verifies it and injects owner_id/team_id.
    // The session-signing secret is generated once in Secrets Manager.
    // ========================================================================

    // Login Lambda (UNAUTHENTICATED — the team code is the login secret).
    const teamLoginLambda = new lambdaNodejs.NodejsFunction(this, 'TeamLoginLambda', {
      functionName: 'af-community-team-login',
      runtime: lambda.Runtime.NODEJS_22_X,
      entry: path.join(__dirname, '../../lambda/team-login/index.ts'),
      handler: 'handler',
      timeout: cdk.Duration.seconds(15),
      environment: {
        TEAMS_TABLE: data.teamsTable.tableName,
        AGENTS_TABLE: data.agentsTable.tableName,
        TOURNAMENTS_TABLE: data.tournamentsTable.tableName,
        STANDINGS_TABLE: data.standingsTable.tableName,
        TEAMS_CODE_INDEX: 'team_code-index',
        TOURNAMENTS_EVENT_INDEX: 'event_code-index',
        SESSION_SECRET: sessionSecret.secretValue.unsafeUnwrap(),
        // Player session lifetime (seconds). Team codes are event-scoped, so a
        // long session avoids logging players out mid-tournament. 24h default;
        // bump here (e.g. 172800 for 48h) without any code change.
        SESSION_TTL_SECONDS: '86400',
      },
      bundling: { minify: true, sourceMap: true },
    });
    // login reads teams; registration (Task 10.1) writes teams + agent slots;
    // public standings read (Task 10.2) reads standings.
    data.teamsTable.grantReadWriteData(teamLoginLambda);
    data.agentsTable.grantWriteData(teamLoginLambda);
    data.tournamentsTable.grantReadData(teamLoginLambda);
    data.standingsTable.grantReadData(teamLoginLambda);

    // POST /v1/teams/login + POST /v1/tournaments/register — no authorizer
    // (the team code / event code are the secrets). Both handled by the login Lambda.
    const teamLoginIntegration = new apigateway.LambdaIntegration(teamLoginLambda);
    teamsResource.addResource('login').addMethod('POST', teamLoginIntegration);
    const publicTournaments = v1Resource.addResource('tournaments');
    publicTournaments.addResource('register').addMethod('POST', teamLoginIntegration);
    // GET /v1/tournaments/{tournamentId}/standings — public leaderboard (Task 10.2)
    // Public leaderboard by shareable slug (the /e/{slug} link) — no auth.
    publicTournaments.addResource('by-slug').addResource('{slug}').addResource('standings')
      .addMethod('GET', teamLoginIntegration);
    publicTournaments.addResource('{tournamentId}').addResource('standings')
      .addMethod('GET', teamLoginIntegration);

    // ========================================================================
    // Match orchestration (Task 7.1/7.3) — async Match Runner + trigger.
    // ------------------------------------------------------------------------
    // The Runner is a Python Lambda (runs the engine). A full match's worst-case
    // wall-clock (~6 min at the 5s decision-timeout ceiling; agents fan out
    // concurrently) fits Lambda's 15-min limit with margin (Task 7.3), so no
    // always-on Fargate is introduced. The trigger creates a session and invokes
    // the Runner asynchronously (InvocationType=Event) so the browser polls.
    // ========================================================================

    // Trigger Lambda: validate + create the session, then launch the co-located
    // Game Hub task (which runs the simulation itself). No Match Runner Lambda:
    // the hub task replaced it (near-realtime streaming, Task 8.x).
    const practiceMatchLambda = new lambdaNodejs.NodejsFunction(this, 'PracticeMatchLambda', {
      functionName: 'af-community-practice-match',
      runtime: lambda.Runtime.NODEJS_22_X,
      entry: path.join(__dirname, '../../lambda/practice-match/index.ts'),
      handler: 'handler',
      timeout: cdk.Duration.seconds(30),
      environment: {
        SESSIONS_TABLE: data.sessionsTable.tableName,
        SESSIONS_MATCH_INDEX: 'match_id-index',   // look up a live match's session by match_id
        AGENTS_TABLE: data.agentsTable.tableName,
        TEAMS_TABLE: data.teamsTable.tableName,
        MATCHES_TABLE: data.matchesTable.tableName,
        FRAME_BUCKET: data.frameStreamBucket.bucketName,   // raw-replies read (Req 10.1)
        // Game Hub on-demand launch (G2): RunTask the per-match hub + return its
        // trust-free wss:// CloudFront URL. Launched at MATCH START now.
        HUB_ENDPOINTS_TABLE: gameHub.endpointsTable.tableName,
        HUB_CLUSTER_ARN: gameHub.cluster.clusterArn,
        HUB_TASK_DEF_ARN: gameHub.taskDefinition.taskDefinitionArn,
        HUB_SUBNETS: gameHub.subnetIds.join(','),
        HUB_SECURITY_GROUP: gameHub.securityGroupId,
        HUB_CONTAINER_NAME: gameHub.containerName,
        HUB_URL_BASE: gameHub.hubUrl,
      },
      bundling: { minify: true, sourceMap: true },
    });
    data.sessionsTable.grantReadWriteData(practiceMatchLambda);
    data.agentsTable.grantReadData(practiceMatchLambda);
    data.teamsTable.grantReadData(practiceMatchLambda);
    data.matchesTable.grantReadData(practiceMatchLambda);   // match history (Task 10A.3)
    data.frameStreamBucket.grantRead(practiceMatchLambda);  // raw per-tick replies (Req 10.1)
    gameHub.grantLaunch(practiceMatchLambda);               // ecs:RunTask + PassRole (G2)

    const practiceIntegration = new apigateway.LambdaIntegration(practiceMatchLambda);
    // POST /v1/practice-matches + GET /v1/sessions/{sessionId} + GET /v1/matches (history)
    // Player-facing: dual-mode authorizer (G1).
    v1Resource.addResource('practice-matches').addMethod('POST', practiceIntegration, playerAuthOpts);
    v1Resource.addResource('sessions').addResource('{sessionId}')
      .addMethod('GET', practiceIntegration, playerAuthOpts);
    // NOTE: /v1/matches (GET history) is added on the shared `matches` resource
    // below, next to the narration routes, to avoid a duplicate resource.

    // ========================================================================
    // Narration / summary / coach-chat (Task 10.3) — Bedrock-backed.
    // ========================================================================
    const narrationLambda = new lambdaNodejs.NodejsFunction(this, 'NarrationLambda', {
      functionName: 'af-community-narration',
      runtime: lambda.Runtime.NODEJS_22_X,
      entry: path.join(__dirname, '../../lambda/narration/index.ts'),
      handler: 'handler',
      timeout: cdk.Duration.seconds(30),
      environment: {
        MATCHES_TABLE: data.matchesTable.tableName,
        NARRATION_MODEL: 'us.amazon.nova-micro-v1:0',   // low-cost default (Req 8.4)
      },
      bundling: { minify: true, sourceMap: true },
    });
    data.matchesTable.grantReadWriteData(narrationLambda);
    narrationLambda.addToRolePolicy(new iam.PolicyStatement({
      effect: iam.Effect.ALLOW,
      actions: ['bedrock:InvokeModel'],
      resources: ['*'],
    }));

    const narrationIntegration = new apigateway.LambdaIntegration(narrationLambda);
    // /v1/matches (GET history → practice-match Lambda) +
    // /v1/matches/{matchId}/summary|narration|coach-chat (→ narration Lambda)
    // All player-facing: dual-mode authorizer (team-code players + admins, G1).
    const matchesResource = v1Resource.addResource('matches');
    matchesResource.addMethod('GET', practiceIntegration, playerAuthOpts);   // history (Task 10A.3)
    const matchByIdResource = matchesResource.addResource('{matchId}');
    matchByIdResource.addResource('summary').addMethod('GET', narrationIntegration, playerAuthOpts);
    matchByIdResource.addResource('narration').addMethod('GET', narrationIntegration, playerAuthOpts);
    // GET /v1/matches/{matchId}/raw-replies — ground-truth agent replies (Req 10.1)
    matchByIdResource.addResource('raw-replies').addMethod('GET', practiceIntegration, playerAuthOpts);
    // POST /v1/matches/{matchId}/hub — launch the on-demand Game Hub + get its wss URL (G2)
    matchByIdResource.addResource('hub').addMethod('POST', practiceIntegration, playerAuthOpts);
    const coachChatResource = matchByIdResource.addResource('coach-chat');
    coachChatResource.addMethod('GET', narrationIntegration, playerAuthOpts);
    coachChatResource.addMethod('POST', narrationIntegration, playerAuthOpts);
    v1Resource.addResource('narration').addResource('models')
      .addMethod('GET', narrationIntegration, playerAuthOpts);

    // Player self-service convenience route: the caller's own team.
    const meResource = v1Resource.addResource('me');
    meResource.addResource('team').addMethod('GET', teamIntegration, playerAuthOpts);

    // ========================================================================
    // Frontend hosting (S3 + CloudFront)
    // ========================================================================

    // S3 bucket for frontend static assets (block all public access)
    const frontendBucket = new s3.Bucket(this, 'FrontendBucket', {
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
      autoDeleteObjects: true,
      encryption: s3.BucketEncryption.S3_MANAGED,
    });

    // API Gateway domain for CloudFront custom origin
    const apiDomainName = `${api.restApiId}.execute-api.${this.region}.amazonaws.com`;

    // CloudFront distribution using the modern Distribution construct
    // Two origins: S3 for static assets (default), API Gateway for /api/*
    const distribution = new cf.Distribution(this, 'FrontendDistribution', {
      defaultBehavior: {
        origin: origins.S3BucketOrigin.withOriginAccessControl(frontendBucket),
        viewerProtocolPolicy: cf.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
      },
      additionalBehaviors: {
        '/api/*': {
          origin: new origins.HttpOrigin(apiDomainName, {
            protocolPolicy: cf.OriginProtocolPolicy.HTTPS_ONLY,
          }),
          viewerProtocolPolicy: cf.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
          allowedMethods: cf.AllowedMethods.ALLOW_ALL,
          cachePolicy: cf.CachePolicy.CACHING_DISABLED,
          originRequestPolicy: cf.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
        },
      },
      // SPA routing: serve index.html for 403/404
      errorResponses: [
        {
          httpStatus: 403,
          responseHttpStatus: 200,
          responsePagePath: '/index.html',
          ttl: cdk.Duration.seconds(0),
        },
        {
          httpStatus: 404,
          responseHttpStatus: 200,
          responsePagePath: '/index.html',
          ttl: cdk.Duration.seconds(0),
        },
      ],
      defaultRootObject: 'index.html',
    });

    // Build frontend using s3deploy.Source.asset with bundling
    const frontendDir = path.join(__dirname, '../../frontend');

    const frontendAsset = s3deploy.Source.asset(frontendDir, {
      bundling: {
        image: cdk.DockerImage.fromRegistry('node:22-slim'),
        command: [
          'bash', '-c',
          'npm install && npm run build && cp -r dist/* /asset-output/',
        ],
        local: {
          tryBundle(outputDir: string): boolean {
            try {
              execSync('npm install', {
                cwd: frontendDir,
                stdio: 'inherit',
              });
              execSync('npm run build', {
                cwd: frontendDir,
                stdio: 'inherit',
              });
              const distDir = path.join(frontendDir, 'dist');
              copyDirRecursive(distDir, outputDir);
              return true;
            } catch {
              return false;
            }
          },
        },
      },
    });

    // Runtime configuration deployed as aws-exports.json
    const cloudFrontDomain = `https://${distribution.distributionDomainName}`;

    // The admin API builds shareable public-leaderboard links (/e/{slug}); give
    // it the site origin so those links are absolute. Added post-construction
    // since the CloudFront domain isn't known until the distribution exists.
    adminApiLambda.addEnvironment('PUBLIC_BASE_URL', cloudFrontDomain);
    const exportsAsset = s3deploy.Source.jsonData('aws-exports.json', {
      region: this.region,
      Auth: {
        Cognito: {
          userPoolId: this.userPool.userPoolId,
          userPoolClientId: this.userPoolClient.userPoolClientId,
        },
      },
      API: {
        REST: {
          RestApi: {
            endpoint: `${cloudFrontDomain}/api/v1`,
          },
        },
      },
      // Game Hub base the SPA points the Unity (Track B) viewer at (G2): a
      // trust-free wss:// on the CloudFront domain. The SPA POSTs
      // /matches/{id}/hub to launch the on-demand task, then connects to
      // `${GameHub.url}/${matchId}`.
      GameHub: {
        url: gameHub.hubUrl,
      },
    });

    // Single BucketDeployment with frontend assets and runtime config
    // NOTE: this deploys to the bucket ROOT and prunes by default. The Unity
    // build lives under `wasm/` (a separate BucketDeployment below). Without an
    // exclude, this deployment's prune step deletes every `wasm/*` object the
    // Unity deployment uploaded — leaving `/wasm` empty so the loader URL 404s,
    // CloudFront serves index.html, and the SPA throws
    // "createUnityInstance is not a function". Exclude the Unity prefix so the
    // two deployments never fight over the same bucket.
    const frontendDeployment = new s3deploy.BucketDeployment(this, 'FrontendDeployment', {
      sources: [frontendAsset, exportsAsset],
      destinationBucket: frontendBucket,
      distribution,
      distributionPaths: ['/*'],
      // wasm/ and avatars/ are written by custom resources below; do not prune them.
      exclude: ['wasm/*', 'avatars/*'],
    });

    // ========================================================================
    // Unity WebGL build hosting — the Track B match viewer.
    // ------------------------------------------------------------------------
    // The Unity client is AWS's and is NOT part of this repository. By default
    // a custom resource (Lambda in lambda/unity_fetch) downloads it from the
    // public site into this stack's own frontend bucket under `wasm/` at deploy
    // time, then invalidates CloudFront for /wasm/*. The SPA (UnityMatchViewer)
    // boots it from `/wasm/`.
    //
    //   unityBuildSource     'fetch' (default) | 'local'
    //   unityBuildSourceUrl  where to fetch from (default: the public site; set it
    //                        to point at a mirror)
    //   unityBuildVersion    bump to re-fetch; unchanged means routine deploys
    //                        never touch the build
    //
    // Each can be a stack prop or CDK context (-c unityBuildSource=local ...).
    // 'local' uploads .unity-build/wasm/** (see download-unity-build.sh) with a
    // BucketDeployment, for offline deploys.
    // ========================================================================
    const unitySource =
      props?.unityBuildSource ?? this.node.tryGetContext('unityBuildSource') ?? 'fetch';
    if (unitySource !== 'fetch' && unitySource !== 'local') {
      throw new Error(`unityBuildSource must be 'fetch' or 'local', got '${unitySource}'`);
    }
    // Whatever puts the Unity bundles into the bucket; the avatar extraction runs after it.
    let unityBundlesReady: Construct;
    if (unitySource === 'local') {
      const unityBuildDir = path.join(__dirname, '../../.unity-build/wasm');
      if (
        !fs.existsSync(path.join(unityBuildDir, 'Build', 'asw-agentic-soccer-web.loader.js'))
      ) {
        throw new Error(
          `unityBuildSource=local needs ${unityBuildDir}; run ./download-unity-build.sh first ` +
            'or deploy with the default (fetch at deploy time).',
        );
      }
      const unityDeployment = new s3deploy.BucketDeployment(this, 'UnityBuildDeployment', {
        sources: [s3deploy.Source.asset(unityBuildDir)],
        destinationBucket: frontendBucket,
        destinationKeyPrefix: 'wasm',
        distribution,
        distributionPaths: ['/wasm/*'],
        // The build is ~150MB; the default 512MB /tmp cannot hold the zip plus
        // its extracted files.
        memoryLimit: 2048,
        ephemeralStorageSize: cdk.Size.mebibytes(2048),
        prune: false,
      });
      // Run after the frontend deployment so `wasm/` is the final state.
      unityDeployment.node.addDependency(frontendDeployment);
      unityBundlesReady = unityDeployment;
    } else {
      const unitySourceUrl: string =
        props?.unityBuildSourceUrl ??
        this.node.tryGetContext('unityBuildSourceUrl') ??
        'https://agentic-football.aws.dev/wasm/';
      const unityVersion: string = String(
        props?.unityBuildVersion ?? this.node.tryGetContext('unityBuildVersion') ?? '1',
      );
      const unityFetchFn = new lambda.Function(this, 'UnityFetchFunction', {
        runtime: lambda.Runtime.PYTHON_3_12,
        handler: 'handler.handler',
        code: lambda.Code.fromAsset(path.join(__dirname, '../../lambda/unity_fetch'), {
          exclude: ['tests', '__pycache__', '*.pyc'],
        }),
        description: 'Downloads the Unity WebGL build into the frontend bucket at deploy time',
        timeout: cdk.Duration.minutes(15),
        // Files are streamed to S3 without touching disk; memory and /tmp are
        // headroom for multipart buffers (the build is ~150MB).
        memorySize: 1024,
        ephemeralStorageSize: cdk.Size.mebibytes(1024),
      });
      unityFetchFn.addToRolePolicy(
        new iam.PolicyStatement({
          actions: ['s3:PutObject', 's3:GetObject', 's3:DeleteObject', 's3:AbortMultipartUpload'],
          resources: [frontendBucket.arnForObjects('wasm/*')],
        }),
      );
      unityFetchFn.addToRolePolicy(
        new iam.PolicyStatement({
          actions: ['cloudfront:CreateInvalidation'],
          resources: [
            this.formatArn({
              service: 'cloudfront',
              region: '',
              resource: 'distribution',
              resourceName: distribution.distributionId,
            }),
          ],
        }),
      );
      const unityProvider = new cr.Provider(this, 'UnityFetchProvider', {
        onEventHandler: unityFetchFn,
      });
      // Re-runs only on create or when SourceUrl/BuildVersion change (the
      // handler ignores other property changes).
      const unityBuild = new cdk.CustomResource(this, 'UnityBuild', {
        serviceToken: unityProvider.serviceToken,
        properties: {
          BucketName: frontendBucket.bucketName,
          Prefix: 'wasm',
          DistributionId: distribution.distributionId,
          SourceUrl: unitySourceUrl,
          BuildVersion: unityVersion,
        },
      });
      // After the frontend deployment (which excludes wasm/*), so wasm/ is the final state.
      unityBuild.node.addDependency(frontendDeployment);
      unityBundlesReady = unityBuild;
      new cdk.CfnOutput(this, 'UnityBuildFileCount', {
        value: unityBuild.getAttString('FileCount'),
        description: 'Files fetched for the Unity viewer (wasm/.unity-build-manifest.json lists sizes and SHA-256)',
      });
      new cdk.CfnOutput(this, 'UnityBuildManifestSha256', {
        value: unityBuild.getAttString('ManifestSha256'),
        description: 'SHA-256 over the fetched files (key, size, SHA-256)',
      });
    }
    // ========================================================================
    // Avatar images (player sprites and coach portraits)
    // ------------------------------------------------------------------------
    // Provisioned at deploy time from the Unity bundles above, which are
    // already in this bucket: a second custom resource (lambda/avatar_extract)
    // reads the character_* and coach_* bundles from `wasm/` and writes PNGs
    // under `avatars/`. It is separate from the Unity fetch because it needs
    // its own dependencies (UnityPy and Pillow, in a layer), and because the
    // two fail differently: a failed Unity fetch fails the deploy, while a
    // failed extraction only logs a warning and serves generic placeholders.
    // With unityBuildSource=local the bundles come from the same bucket
    // (uploaded from .unity-build/wasm), so both modes behave alike. Re-runs
    // follow the Unity fetch: on create, or when unityBuildSourceUrl,
    // unityBuildVersion or the extractor's own version change.
    // ========================================================================
    const avatarFn = new lambda.Function(this, 'AvatarExtractFunction', {
      runtime: lambda.Runtime.PYTHON_3_12,
      architecture: lambda.Architecture.X86_64,
      handler: 'handler.handler',
      code: lambda.Code.fromAsset(path.join(__dirname, '../../lambda/avatar_extract'), {
        exclude: ['tests', '__pycache__', '*.pyc'],
      }),
      layers: [
        createAvatarLayer(this, 'AvatarExtractLayer', path.join(__dirname, '../../lambda/avatar_extract_layer')),
      ],
      description: 'Provisions the avatar images from the Unity bundles at deploy time',
      timeout: cdk.Duration.minutes(5),
      memorySize: 1536,
    });
    avatarFn.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ['s3:GetObject'],
        resources: [frontendBucket.arnForObjects('wasm/StreamingAssets/aa/WebGL/*')],
      }),
    );
    avatarFn.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ['s3:ListBucket'],
        resources: [frontendBucket.bucketArn],
        conditions: { StringLike: { 's3:prefix': ['wasm/StreamingAssets/aa/WebGL/*'] } },
      }),
    );
    avatarFn.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ['s3:PutObject', 's3:GetObject', 's3:DeleteObject'],
        resources: [frontendBucket.arnForObjects('avatars/*')],
      }),
    );
    avatarFn.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ['cloudfront:CreateInvalidation'],
        resources: [
          this.formatArn({
            service: 'cloudfront',
            region: '',
            resource: 'distribution',
            resourceName: distribution.distributionId,
          }),
        ],
      }),
    );
    const avatarProvider = new cr.Provider(this, 'AvatarExtractProvider', {
      onEventHandler: avatarFn,
    });
    const avatarArt = new cdk.CustomResource(this, 'AvatarArt', {
      serviceToken: avatarProvider.serviceToken,
      properties: {
        BucketName: frontendBucket.bucketName,
        Prefix: 'avatars',
        SourcePrefix: 'wasm',
        DistributionId: distribution.distributionId,
        SourceUrl:
          unitySource === 'local'
            ? 'local'
            : (props?.unityBuildSourceUrl ??
                this.node.tryGetContext('unityBuildSourceUrl') ??
                'https://agentic-football.aws.dev/wasm/'),
        BuildVersion: String(
          props?.unityBuildVersion ?? this.node.tryGetContext('unityBuildVersion') ?? '1',
        ),
        // Bump when the extraction code changes so existing deployments redo it.
        ExtractorVersion: '1',
      },
    });
    avatarArt.node.addDependency(frontendDeployment);
    avatarArt.node.addDependency(unityBundlesReady);
    new cdk.CfnOutput(this, 'AvatarStatus', {
      value: avatarArt.getAttString('Status'),
      description: "Avatar images: 'extracted' (real images), 'partial' or 'placeholders' "
        + '(generic images; see avatars/.avatar-manifest.json in the bucket for the reasons)',
    });
    // ========================================================================
    // Admin account seeding (custom resource)
    // ========================================================================

    // Admin Seed Custom Resource Lambda (TypeScript bundled with esbuild)
    const adminSeedLambda = new lambdaNodejs.NodejsFunction(this, 'AdminSeedFunction', {
      functionName: 'af-admin-seed',
      runtime: lambda.Runtime.NODEJS_22_X,
      entry: path.join(__dirname, '../../lambda/admin-seed/index.ts'),
      handler: 'handler',
      timeout: cdk.Duration.seconds(60),
      environment: {
        USER_POOL_ID: this.userPool.userPoolId,
      },
      bundling: {
        minify: true,
        sourceMap: true,
      },
    });

    // Grant the Lambda permissions for Cognito admin operations on the User Pool
    adminSeedLambda.addToRolePolicy(
      new iam.PolicyStatement({
        effect: iam.Effect.ALLOW,
        actions: [
          'cognito-idp:AdminGetUser',
          'cognito-idp:AdminCreateUser',
          'cognito-idp:AdminSetUserPassword',
          'cognito-idp:AdminAddUserToGroup',
          'cognito-idp:CreateGroup',
        ],
        resources: [this.userPool.userPoolArn],
      })
    );

    // CDK Custom Resource that invokes the admin seed Lambda on stack creation
    const adminSeedProvider = new cr.Provider(this, 'AdminSeedProvider', {
      onEventHandler: adminSeedLambda,
    });

    const adminSeedResource = new cdk.CustomResource(this, 'AdminSeedResource', {
      serviceToken: adminSeedProvider.serviceToken,
      properties: {
        UserPoolId: this.userPool.userPoolId,
      },
    });

    // ========================================================================
    // Stack outputs
    // ========================================================================

    new cdk.CfnOutput(this, 'UserInterfaceDomainName', {
      value: cloudFrontDomain,
      description: 'CloudFront Distribution URL for the frontend application',
    });

    new cdk.CfnOutput(this, 'GameHubUrl', {
      value: gameHub.hubUrl,
      description: 'Trust-free wss:// Game Hub base (CloudFront) for the Unity match viewer. '
        + 'On-demand Fargate per match via Lambda@Edge; ~$0 idle, no domain/cert needed.',
    });

    new cdk.CfnOutput(this, 'AdminPassword', {
      value: adminSeedResource.getAttString('AdminPassword'),
      description: 'Generated admin password (only set on first deployment when user is created)',
    });

    new cdk.CfnOutput(this, 'BotTeamsTableName', {
      value: botTeamsTable.tableName,
      description: 'DynamoDB table holding the 3 registered bot opponent teams',
    });

    new cdk.CfnOutput(this, 'BotRuntimeCount', {
      value: String(Object.keys(botRuntimes).length),
      description: 'Number of deployed bot AgentCore runtimes (expected 15)',
    });

    new cdk.CfnOutput(this, 'AgentCoreRuntimeRoleArn', {
      value: agentCoreRuntimeRole.roleArn,
      description: 'IAM Role ARN for AgentCore Runtime instances (use when provisioning a runtime)',
    });
  }
}

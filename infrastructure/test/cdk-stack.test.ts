import * as cdk from 'aws-cdk-lib';
import { Template, Match } from 'aws-cdk-lib/assertions';
import { CdkStack } from '../lib/cdk-stack';

// Force CDK to skip all bundling during tests
process.env.CDK_BUNDLING_STACKS = '';

describe('CdkStack - Agentic Football Community Edition shell', () => {
  let template: Template;

  beforeAll(() => {
    const app = new cdk.App();
    const stack = new CdkStack(app, 'TestStack');
    template = Template.fromStack(stack);
  });

  // =========================================================================
  // Empty shell resource shape
  // =========================================================================

  describe('shell resource shape', () => {
    test('has all DynamoDB tables (profiles + bot-teams + 7 data-layer + hub-endpoints)', () => {
      // af-user-profiles (shell) + af-bot-teams (4.2) + 7 data-layer tables (5.1)
      // + af-hub-endpoints (G2).
      template.resourceCountIs('AWS::DynamoDB::Table', 10);
    });

    test('has no AppSync GraphQL API (stripped with the maze game domain)', () => {
      template.resourceCountIs('AWS::AppSync::GraphQLApi', 0);
    });

    test('has no SageMaker domain (fine-tuning domain stripped)', () => {
      template.resourceCountIs('AWS::SageMaker::Domain', 0);
    });
  });

  // =========================================================================
  // Cognito (auth)
  // =========================================================================

  describe('Cognito', () => {
    test('has a single User Pool named af-user-pool', () => {
      template.resourceCountIs('AWS::Cognito::UserPool', 1);
      template.hasResourceProperties('AWS::Cognito::UserPool', {
        UserPoolName: 'af-user-pool',
      });
    });

    test('has an app client with SRP auth and no secret', () => {
      template.hasResourceProperties('AWS::Cognito::UserPoolClient', {
        ClientName: 'af-app-client',
        GenerateSecret: false,
        ExplicitAuthFlows: Match.arrayWith(['ALLOW_USER_SRP_AUTH']),
      });
    });

    test('has an admin group', () => {
      template.hasResourceProperties('AWS::Cognito::UserPoolGroup', {
        GroupName: 'admin',
      });
    });
  });

  // =========================================================================
  // UserProfiles table
  // =========================================================================

  describe('UserProfiles table', () => {
    test('is named af-user-profiles with userId partition key', () => {
      template.hasResourceProperties('AWS::DynamoDB::Table', {
        TableName: 'af-user-profiles',
        KeySchema: [
          { AttributeName: 'userId', KeyType: 'HASH' },
        ],
      });
    });

    test('uses PAY_PER_REQUEST billing mode', () => {
      template.hasResourceProperties('AWS::DynamoDB::Table', {
        TableName: 'af-user-profiles',
        BillingMode: 'PAY_PER_REQUEST',
      });
    });
  });

  // =========================================================================
  // Profile API
  // =========================================================================

  describe('Profile API', () => {
    test('has a REST API named af-community-profile-api', () => {
      template.hasResourceProperties('AWS::ApiGateway::RestApi', {
        Name: 'af-community-profile-api',
      });
    });

    test('has a Cognito authorizer', () => {
      template.hasResourceProperties('AWS::ApiGateway::Authorizer', {
        Name: 'af-cognito-authorizer',
        Type: 'COGNITO_USER_POOLS',
      });
    });
  });

  // =========================================================================
  // Team & agent API (Task 5.2 / 5.3)
  // =========================================================================

  describe('Team & agent API', () => {
    test('has the team-api Lambda', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'af-community-team-api',
      });
    });

    test('exposes teams + agents API Gateway resources', () => {
      const resources = template.findResources('AWS::ApiGateway::Resource');
      const paths = Object.values(resources).map((r: any) => r.Properties.PathPart);
      for (const p of ['teams', 'mine', '{teamId}', 'agents', '{agentId}', 'test']) {
        expect(paths).toContain(p);
      }
    });
  });

  // =========================================================================
  // Two-tier auth (Task 6.1 / 6.2)
  // =========================================================================

  describe('Two-tier auth', () => {
    test('has the admin API Lambda (Cognito-authed admin gate)', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'af-community-admin-api',
      });
    });

    test('exposes admin/tournaments resource', () => {
      const resources = template.findResources('AWS::ApiGateway::Resource');
      const paths = Object.values(resources).map((r: any) => r.Properties.PathPart);
      expect(paths).toContain('admin');
      expect(paths).toContain('tournaments');
      expect(paths).toContain('login');
    });

    test('has the team-login + player-authorizer lambdas', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'af-community-team-login',
      });
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'af-community-player-authorizer',
      });
    });

    test('has a custom (team-code) API Gateway authorizer', () => {
      template.hasResourceProperties('AWS::ApiGateway::Authorizer', {
        Name: 'af-team-code-authorizer',
        Type: 'REQUEST',
      });
    });

    test('has the player session-signing secret', () => {
      template.hasResourceProperties('AWS::SecretsManager::Secret', {
        Name: 'af-player-session-secret',
      });
    });
  });

  // =========================================================================
  // Match orchestration (Task 7.1 / 7.3)
  // =========================================================================

  describe('Match orchestration', () => {
    // The match now runs INSIDE the Game Hub Fargate task (co-located
    // near-realtime streaming), so there is NO separate Match Runner Lambda.
    test('does NOT define a standalone Match Runner Lambda', () => {
      const fns = template.findResources('AWS::Lambda::Function');
      const names = Object.values(fns).map((f: any) => f.Properties.FunctionName);
      expect(names).not.toContain('af-community-match-runner');
    });

    test('the Game Hub task runs the live simulation (HUB_MODE=live + spec tables)', () => {
      template.hasResourceProperties('AWS::ECS::TaskDefinition', {
        Family: 'af-game-hub',
        ContainerDefinitions: Match.arrayWith([
          Match.objectLike({
            Environment: Match.arrayWith([
              { Name: 'HUB_MODE', Value: 'live' },
            ]),
          }),
        ]),
      });
    });

    test('the Game Hub task role can invoke AgentCore runtimes (both teams)', () => {
      template.hasResourceProperties('AWS::IAM::Policy', {
        PolicyDocument: {
          Statement: Match.arrayWith([
            Match.objectLike({
              Action: 'bedrock-agentcore:InvokeAgentRuntime',
              Effect: 'Allow',
            }),
          ]),
        },
      });
    });

    test('has the practice-match trigger Lambda', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'af-community-practice-match',
      });
    });

    test('exposes practice-matches + sessions resources', () => {
      const resources = template.findResources('AWS::ApiGateway::Resource');
      const paths = Object.values(resources).map((r: any) => r.Properties.PathPart);
      expect(paths).toContain('practice-matches');
      expect(paths).toContain('sessions');
      expect(paths).toContain('{sessionId}');
      expect(paths).toContain('matches');        // owner-scoped match history (10A.3)
      expect(paths).toContain('raw-replies');    // ground-truth agent replies (Req 10.1)
      expect(paths).toContain('hub');            // on-demand Game Hub launch (G2)
    });
  });

  // =========================================================================
  // League: tournaments, standings, narration (Section 10)
  // =========================================================================

  describe('League APIs', () => {
    test('exposes admin tournament lifecycle + public-link resources', () => {
      const resources = template.findResources('AWS::ApiGateway::Resource');
      const paths = Object.values(resources).map((r: any) => r.Properties.PathPart);
      expect(paths).toContain('status');
      expect(paths).toContain('public-link');
      expect(paths).toContain('register');       // player registration
      expect(paths).toContain('standings');      // public leaderboard
      expect(paths).toContain('by-slug');         // public leaderboard by shareable slug (/e/{slug})
      expect(paths).toContain('team-codes');     // admin team-code mint/list (10A.4)
    });

    test('the admin tournaments resource supports GET (list) and POST (create)', () => {
      // Find the /v1/admin/tournaments resource logical id, then assert both methods.
      const resources = template.findResources('AWS::ApiGateway::Resource');
      const tournamentsId = Object.entries(resources).find(
        ([, r]: any) => r.Properties.PathPart === 'tournaments',
      )?.[0];
      expect(tournamentsId).toBeDefined();
      for (const httpMethod of ['GET', 'POST']) {
        template.hasResourceProperties('AWS::ApiGateway::Method', {
          HttpMethod: httpMethod,
          ResourceId: { Ref: tournamentsId },
        });
      }
    });

    test('has the narration Lambda + summary/narration/coach-chat resources', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'af-community-narration',
      });
      const resources = template.findResources('AWS::ApiGateway::Resource');
      const paths = Object.values(resources).map((r: any) => r.Properties.PathPart);
      expect(paths).toContain('summary');
      expect(paths).toContain('coach-chat');
      expect(paths).toContain('models');
    });
  });

  // =========================================================================
  // Hosting
  // =========================================================================

  describe('Hosting', () => {
    test('has CloudFront distributions (frontend + game hub)', () => {
      // Frontend SPA distribution + the Game Hub distribution (G2).
      template.resourceCountIs('AWS::CloudFront::Distribution', 2);
    });
  });

  // =========================================================================
  // Game Hub — ON-DEMAND Fargate per match, CloudFront + Lambda@Edge (Task 8.2 / G2)
  // =========================================================================

  describe('Game Hub (on-demand $0-idle, trust-free wss://)', () => {
    test('has an ECS cluster + task definition but NO standing service', () => {
      template.hasResourceProperties('AWS::ECS::Cluster', { ClusterName: 'af-game-hub' });
      template.hasResourceProperties('AWS::ECS::TaskDefinition', {
        Family: 'af-game-hub',
        RequiresCompatibilities: Match.arrayWith(['FARGATE']),
      });
      // On-demand (RunTask per match) — there must be no always-on ECS service.
      template.resourceCountIs('AWS::ECS::Service', 0);
    });

    test('has NO load balancer (no standing NLB/ALB cost)', () => {
      template.resourceCountIs('AWS::ElasticLoadBalancingV2::LoadBalancer', 0);
    });

    test('has the hub endpoints table (edge IP lookup) with TTL', () => {
      template.hasResourceProperties('AWS::DynamoDB::Table', {
        TableName: 'af-hub-endpoints',
        KeySchema: [{ AttributeName: 'match_id', KeyType: 'HASH' }],
        TimeToLiveSpecification: { AttributeName: 'expires_at', Enabled: true },
      });
    });

    test('the hub task env wires frames + matches + endpoints tables', () => {
      for (const name of ['FRAME_BUCKET', 'MATCHES_TABLE', 'HUB_ENDPOINTS_TABLE', 'PORT']) {
        template.hasResourceProperties('AWS::ECS::TaskDefinition', {
          ContainerDefinitions: Match.arrayWith([
            Match.objectLike({
              Environment: Match.arrayWith([Match.objectLike({ Name: name })]),
            }),
          ]),
        });
      }
    });

    test('the hub CloudFront behavior forwards to a Lambda@Edge origin resolver, caching disabled', () => {
      template.hasResourceProperties('AWS::CloudFront::Distribution', {
        DistributionConfig: Match.objectLike({
          DefaultCacheBehavior: Match.objectLike({
            LambdaFunctionAssociations: Match.arrayWith([
              Match.objectLike({ EventType: 'origin-request' }),
            ]),
          }),
        }),
      });
    });

    test('has the Lambda@Edge origin-resolver function', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'af-hub-origin-resolver',
      });
    });

    test('runs in a NAT-free VPC (public subnets only, cost)', () => {
      template.resourceCountIs('AWS::EC2::NatGateway', 0);
    });

    test('hub task passes auto-shutdown timeouts via env (standalone RunTask, no service)', () => {
      template.hasResourceProperties('AWS::ECS::TaskDefinition', {
        Family: 'af-game-hub',
        ContainerDefinitions: Match.arrayWith([
          Match.objectLike({
            Environment: Match.arrayWith([
              { Name: 'IDLE_TIMEOUT_S', Value: '300' },
              { Name: 'STARTUP_TIMEOUT_S', Value: '600' },
            ]),
          }),
        ]),
      });
      template.resourceCountIs('AWS::ECS::Service', 0);
    });
    test('exposes the Game Hub URL as a stack output', () => {
      template.hasOutput('GameHubUrl', {});
    });
  });

  // =========================================================================
  // Bot teams: 15 AgentCore runtimes + 3 opponent registrations (Task 4.2)
  // =========================================================================

  describe('Bot teams (15 runtimes, 3 opponents)', () => {
    test('deploys exactly 15 AgentCore runtimes', () => {
      template.resourceCountIs('AWS::BedrockAgentCore::Runtime', 15);
    });

    test('each bot runtime has OTEL disabled and PUBLIC network', () => {
      // Sample one known runtime name; all share the same OTEL-off env shape.
      template.hasResourceProperties('AWS::BedrockAgentCore::Runtime', {
        AgentRuntimeName: 'af_bot_balanced_gk',
        NetworkConfiguration: { NetworkMode: 'PUBLIC' },
        ProtocolConfiguration: 'HTTP',
        EnvironmentVariables: Match.objectLike({ OTEL_SDK_DISABLED: 'true' }),
      });
    });

    test('bot runtimes use AgentCore CodeZip (managed source, S3) — NOT a container image', () => {
      // Every runtime's artifact is a CodeConfiguration pointing at an S3 zip
      // (direct_code_deploy), so there is no Docker/ECR build for the bots.
      const runtimes = template.findResources('AWS::BedrockAgentCore::Runtime');
      for (const r of Object.values(runtimes) as any[]) {
        const artifact = r.Properties.AgentRuntimeArtifact;
        expect(artifact.CodeConfiguration).toBeDefined();
        expect(artifact.CodeConfiguration.Code.S3).toBeDefined();
        expect(artifact.CodeConfiguration.Runtime).toBe('PYTHON_3_12');
        expect(artifact.CodeConfiguration.EntryPoint).toEqual(['src/main.py']);
        expect(artifact.ContainerConfiguration).toBeUndefined();
      }
    });

    test('the bots build no ECR container images (CodeZip only)', () => {
      // No DockerImageAsset repositories for bots — CodeZip needs none.
      template.resourceCountIs('AWS::ECR::Repository', 0);
    });

    test('runtime names cover all 3 teams and 5 positions', () => {
      const runtimes = template.findResources('AWS::BedrockAgentCore::Runtime');
      const names = Object.values(runtimes).map(
        (r: any) => r.Properties.AgentRuntimeName,
      );
      for (const team of ['balanced', 'aggressive', 'defensive']) {
        for (const pos of ['gk', 'def', 'mid', 'fwd1', 'fwd2']) {
          expect(names).toContain(`af_bot_${team}_${pos}`);
        }
      }
      expect(names.length).toBe(15);
    });

    test('has the bot-teams registration table', () => {
      template.hasResourceProperties('AWS::DynamoDB::Table', {
        TableName: 'af-bot-teams',
        KeySchema: [{ AttributeName: 'team_key', KeyType: 'HASH' }],
      });
    });

    test('has a bot-teams seed Lambda (registers the 3 opponents)', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'af-bot-teams-seed',
      });
    });
  });

  // =========================================================================
  // Data layer: 7 tables + GSIs + S3 frame bucket (Task 5.1)
  // =========================================================================

  describe('Data layer', () => {
    const expectTable = (tableName: string, keySchema: any) => {
      template.hasResourceProperties('AWS::DynamoDB::Table', {
        TableName: tableName,
        KeySchema: keySchema,
      });
    };

    test('af-teams keyed by team_id with team_code + owner_id + tournament_id GSIs', () => {
      template.hasResourceProperties('AWS::DynamoDB::Table', {
        TableName: 'af-teams',
        KeySchema: [{ AttributeName: 'team_id', KeyType: 'HASH' }],
        GlobalSecondaryIndexes: Match.arrayWith([
          Match.objectLike({ IndexName: 'team_code-index' }),
          Match.objectLike({ IndexName: 'owner_id-index' }),
          // Admin team-code listing per tournament (Task 10A.4).
          Match.objectLike({ IndexName: 'tournament_id-index' }),
        ]),
      });
    });

    test('af-agents keyed by team_id + position', () => {
      expectTable('af-agents', [
        { AttributeName: 'team_id', KeyType: 'HASH' },
        { AttributeName: 'position', KeyType: 'RANGE' },
      ]);
    });

    test('af-matches keyed by match_id with tournament_id + owner_id GSIs', () => {
      template.hasResourceProperties('AWS::DynamoDB::Table', {
        TableName: 'af-matches',
        KeySchema: [{ AttributeName: 'match_id', KeyType: 'HASH' }],
        GlobalSecondaryIndexes: Match.arrayWith([
          Match.objectLike({ IndexName: 'tournament_id-index' }),
          // Per-owner match history, newest first (Task 10A.3).
          Match.objectLike({
            IndexName: 'owner_id-index',
            KeySchema: [
              { AttributeName: 'owner_id', KeyType: 'HASH' },
              { AttributeName: 'created_at', KeyType: 'RANGE' },
            ],
          }),
        ]),
      });
    });

    test('af-match-frames keyed by match_id + seq', () => {
      expectTable('af-match-frames', [
        { AttributeName: 'match_id', KeyType: 'HASH' },
        { AttributeName: 'seq', KeyType: 'RANGE' },
      ]);
    });

    test('af-tournaments keyed by tournament_id with event_code GSI', () => {
      template.hasResourceProperties('AWS::DynamoDB::Table', {
        TableName: 'af-tournaments',
        GlobalSecondaryIndexes: Match.arrayWith([
          Match.objectLike({ IndexName: 'event_code-index' }),
        ]),
      });
    });

    test('af-standings keyed by tournament_id + team_id', () => {
      expectTable('af-standings', [
        { AttributeName: 'tournament_id', KeyType: 'HASH' },
        { AttributeName: 'team_id', KeyType: 'RANGE' },
      ]);
    });

    test('af-sessions keyed by session_id', () => {
      expectTable('af-sessions', [{ AttributeName: 'session_id', KeyType: 'HASH' }]);
      // match_id GSI — look up a LIVE match's session (the co-located hub resolves
      // its spec by match_id; the API checks ownership before any af-matches row).
      template.hasResourceProperties('AWS::DynamoDB::Table', {
        TableName: 'af-sessions',
        GlobalSecondaryIndexes: Match.arrayWith([
          Match.objectLike({ IndexName: 'match_id-index' }),
        ]),
      });
    });

    test('has an S3 frame-stream bucket (block public access)', () => {
      // FrontendBucket + FrameStreamBucket + CDK asset/staging buckets exist;
      // assert the frame bucket blocks public access.
      const buckets = template.findResources('AWS::S3::Bucket');
      const anyBlockAll = Object.values(buckets).some(
        (b: any) =>
          b.Properties?.PublicAccessBlockConfiguration?.BlockPublicAcls === true,
      );
      expect(anyBlockAll).toBe(true);
    });
  });

  // =========================================================================
  // Stack outputs
  // =========================================================================

  describe('Stack outputs', () => {
    test('exposes the app URL and admin password outputs', () => {
      template.hasOutput('UserInterfaceDomainName', {});
      template.hasOutput('AdminPassword', {});
    });
  });

  // =========================================================================
  // Unity build: fetched into the deployer's account at deploy time
  // =========================================================================
  describe('Unity build fetch', () => {
    test('is a custom resource with the default public source and no BucketDeployment for it', () => {
      template.hasResourceProperties('AWS::CloudFormation::CustomResource', {
        Prefix: 'wasm',
        SourceUrl: 'https://agentic-football.aws.dev/wasm/',
        BuildVersion: '1',
      });
      expect(JSON.stringify(template.toJSON())).not.toContain('UnityBuildDeployment');
    });

    test('fetch Lambda has a 15 minute timeout and scoped IAM', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        Handler: 'handler.handler',
        Timeout: 900,
        EphemeralStorage: { Size: 1024 },
      });
      const policies = JSON.stringify(template.findResources('AWS::IAM::Policy'));
      expect(policies).toContain('cloudfront:CreateInvalidation');
      expect(policies).toContain('s3:DeleteObject');
      expect(policies).toContain('/wasm/*');
    });

    test('source URL and version are configurable via props', () => {
      const app = new cdk.App();
      const stack = new CdkStack(app, 'MirrorStack', {
        unityBuildSourceUrl: 'https://mirror.example/wasm/',
        unityBuildVersion: '2',
      });
      Template.fromStack(stack).hasResourceProperties('AWS::CloudFormation::CustomResource', {
        SourceUrl: 'https://mirror.example/wasm/',
        BuildVersion: '2',
      });
    });

    test('unityBuildSource=local fails clearly when .unity-build/wasm is absent', () => {
      const app = new cdk.App({ context: { unityBuildSource: 'local' } });
      expect(() => new CdkStack(app, 'LocalStack')).toThrow(/download-unity-build\.sh/);
    });

    test('exposes file count and checksum outputs', () => {
      template.hasOutput('UnityBuildFileCount', {});
      template.hasOutput('UnityBuildManifestSha256', {});
    });
  });

  // =========================================================================
  // Avatar images: extracted from the fetched Unity bundles at deploy time
  // =========================================================================
  describe('Avatar extraction', () => {
    test('is a second custom resource that runs after the Unity fetch', () => {
      const resources = template.findResources('AWS::CloudFormation::CustomResource');
      const avatar = Object.entries(resources).find(([, r]) => (r as any).Properties.Prefix === 'avatars');
      expect(avatar).toBeDefined();
      const props = (avatar![1] as any).Properties;
      expect(props.SourcePrefix).toBe('wasm');
      expect(props.SourceUrl).toBe('https://agentic-football.aws.dev/wasm/');
      expect(props.BuildVersion).toBe('1');
      const unityId = Object.entries(resources).find(([, r]) => (r as any).Properties.Prefix === 'wasm')![0];
      expect((avatar![1] as any).DependsOn).toContain(unityId);
    });

    test('Lambda is x86_64 Python 3.12 with a layer and scoped IAM', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        Handler: 'handler.handler',
        Architectures: ['x86_64'],
        Runtime: 'python3.12',
        Timeout: 300,
        Layers: Match.anyValue(),
      });
      template.hasResourceProperties('AWS::Lambda::LayerVersion', {
        CompatibleArchitectures: ['x86_64'],
        CompatibleRuntimes: ['python3.12'],
      });
      const policies = JSON.stringify(template.findResources('AWS::IAM::Policy'));
      expect(policies).toContain('/avatars/*');
      expect(policies).toContain('wasm/StreamingAssets/aa/WebGL/*');
    });

    test('the frontend deployment does not prune avatars/', () => {
      template.hasResourceProperties('Custom::CDKBucketDeployment', {
        Exclude: ['wasm/*', 'avatars/*'],
      });
    });

    test('exposes the avatar status output', () => {
      template.hasOutput('AvatarStatus', {});
    });

    test('source URL and version follow the Unity fetch settings', () => {
      const app = new cdk.App();
      const stack = new CdkStack(app, 'AvatarMirrorStack', {
        unityBuildSourceUrl: 'https://mirror.example/wasm/',
        unityBuildVersion: '3',
      });
      Template.fromStack(stack).hasResourceProperties('AWS::CloudFormation::CustomResource', {
        Prefix: 'avatars',
        SourceUrl: 'https://mirror.example/wasm/',
        BuildVersion: '3',
      });
    });
  });

  describe('Game Hub shutdown + reaper', () => {
    test('task def carries the shutdown settings with defaults', () => {
      const env = JSON.stringify(template.findResources('AWS::ECS::TaskDefinition'));
      for (const [k, v] of [['IDLE_TIMEOUT_S', '300'], ['STARTUP_TIMEOUT_S', '600'],
        ['POST_MATCH_GRACE_S', '600'], ['MAX_TASK_LIFETIME_S', '3600'],
        ['MAX_MATCH_DURATION_S', '1200']]) {
        expect(env).toContain(`"Name":"${k}","Value":"${v}"`);
      }
    });

    test('reaper Lambda runs hourly from an EventBridge rule', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'af-game-hub-reaper',
        Handler: 'hub_reaper.index.handler',
        Runtime: 'python3.12',
      });
      template.hasResourceProperties('AWS::Events::Rule', {
        ScheduleExpression: 'rate(1 hour)',
        Targets: Match.arrayWith([Match.objectLike({ Arn: Match.anyValue() })]),
      });
    });

    test('reaper IAM is scoped to the hub cluster and endpoints table', () => {
      const policies = JSON.stringify(template.findResources('AWS::IAM::Policy'));
      expect(policies).toContain('ecs:StopTask');
      expect(policies).toContain('task/');
      expect(policies).toContain('"ecs:cluster"');
      expect(policies).toContain('dynamodb:Scan');
    });

    test('shutdown settings and schedule are configurable via context', () => {
      const app = new cdk.App({ context: { postMatchGraceSeconds: 120, reaperSchedule: 'rate(30 minutes)' } });
      const t = Template.fromStack(new CdkStack(app, 'CtxStack'));
      t.hasResourceProperties('AWS::Events::Rule', { ScheduleExpression: 'rate(30 minutes)' });
      expect(JSON.stringify(t.findResources('AWS::ECS::TaskDefinition')))
        .toContain('"Name":"POST_MATCH_GRACE_S","Value":"120"');
    });
  });
});

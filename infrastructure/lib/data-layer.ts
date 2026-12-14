import * as cdk from 'aws-cdk-lib';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as s3 from 'aws-cdk-lib/aws-s3';
import { Construct } from 'constructs';

/**
 * Task 5.1 — the football data layer: 7 DynamoDB tables (+ GSIs) and the S3
 * frame-stream bucket, matching the schema in design.md.
 *
 *   af-teams        team_id (PK)   GSI: team_code, owner_id   team + formation + cosmetics
 *   af-agents       team_id (PK) / position (SK)              5 per team; ARNs + fitness
 *   af-matches      match_id (PK)  GSI: tournament_id         result, durations, tallies, formations
 *   af-match-frames match_id (PK) / seq (SK)                  decision-tick records (big streams -> S3)
 *   af-tournaments  tournament_id (PK)  GSI: event_code       admin-managed lifecycle
 *   af-standings    tournament_id (PK) / team_id (SK)         derived; recomputed on match complete
 *   af-sessions     session_id (PK)                           async match-run status for polling
 *
 * Large per-match ~50 Hz frame streams live in S3 (matches/{match_id}/frames.msgpack)
 * with a pointer stored on the af-matches item, keeping DynamoDB items small.
 */

export interface DataLayer {
  teamsTable: dynamodb.Table;
  agentsTable: dynamodb.Table;
  matchesTable: dynamodb.Table;
  matchFramesTable: dynamodb.Table;
  tournamentsTable: dynamodb.Table;
  standingsTable: dynamodb.Table;
  sessionsTable: dynamodb.Table;
  frameStreamBucket: s3.Bucket;
}

const STR = dynamodb.AttributeType.STRING;
const NUM = dynamodb.AttributeType.NUMBER;

function baseTableProps(): Partial<dynamodb.TableProps> {
  return {
    billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
    pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
    removalPolicy: cdk.RemovalPolicy.DESTROY,
  };
}

export function createDataLayer(scope: Construct): DataLayer {
  // ---- af-teams -----------------------------------------------------------
  const teamsTable = new dynamodb.Table(scope, 'TeamsTable', {
    tableName: 'af-teams',
    partitionKey: { name: 'team_id', type: STR },
    ...baseTableProps(),
  });
  // Look up a team by its login code (team-code auth, Task 6.2).
  teamsTable.addGlobalSecondaryIndex({
    indexName: 'team_code-index',
    partitionKey: { name: 'team_code', type: STR },
  });
  // List a user's own teams (per-owner scoping, Req 2.5).
  teamsTable.addGlobalSecondaryIndex({
    indexName: 'owner_id-index',
    partitionKey: { name: 'owner_id', type: STR },
  });
  // List teams (team codes) registered in a tournament — admin minting/listing (Task 10A.4).
  teamsTable.addGlobalSecondaryIndex({
    indexName: 'tournament_id-index',
    partitionKey: { name: 'tournament_id', type: STR },
  });

  // ---- af-agents (5 per team) --------------------------------------------
  const agentsTable = new dynamodb.Table(scope, 'AgentsTable', {
    tableName: 'af-agents',
    partitionKey: { name: 'team_id', type: STR },
    sortKey: { name: 'position', type: NUM },   // 0..4 (0 = GK)
    ...baseTableProps(),
  });

  // ---- af-matches ---------------------------------------------------------
  const matchesTable = new dynamodb.Table(scope, 'MatchesTable', {
    tableName: 'af-matches',
    partitionKey: { name: 'match_id', type: STR },
    ...baseTableProps(),
  });
  // List matches in a tournament.
  matchesTable.addGlobalSecondaryIndex({
    indexName: 'tournament_id-index',
    partitionKey: { name: 'tournament_id', type: STR },
  });
  // List a player's own match history (Task 10A.3), newest first via created_at SK.
  matchesTable.addGlobalSecondaryIndex({
    indexName: 'owner_id-index',
    partitionKey: { name: 'owner_id', type: STR },
    sortKey: { name: 'created_at', type: STR },
  });

  // ---- af-match-frames (ordered decision-tick records) --------------------
  const matchFramesTable = new dynamodb.Table(scope, 'MatchFramesTable', {
    tableName: 'af-match-frames',
    partitionKey: { name: 'match_id', type: STR },
    sortKey: { name: 'seq', type: NUM },
    ...baseTableProps(),
  });

  // ---- af-tournaments -----------------------------------------------------
  const tournamentsTable = new dynamodb.Table(scope, 'TournamentsTable', {
    tableName: 'af-tournaments',
    partitionKey: { name: 'tournament_id', type: STR },
    ...baseTableProps(),
  });
  // Join a tournament by its short event code.
  tournamentsTable.addGlobalSecondaryIndex({
    indexName: 'event_code-index',
    partitionKey: { name: 'event_code', type: STR },
  });

  // ---- af-standings (derived) --------------------------------------------
  const standingsTable = new dynamodb.Table(scope, 'StandingsTable', {
    tableName: 'af-standings',
    partitionKey: { name: 'tournament_id', type: STR },
    sortKey: { name: 'team_id', type: STR },
    ...baseTableProps(),
  });

  // ---- af-sessions (async match-run status) ------------------------------
  const sessionsTable = new dynamodb.Table(scope, 'SessionsTable', {
    tableName: 'af-sessions',
    partitionKey: { name: 'session_id', type: STR },
    ...baseTableProps(),
  });
  // Look up a match's session by match_id — needed while a match is LIVE (the
  // hub task resolves its spec by match_id, and the API checks ownership before
  // any af-matches record exists). Matches are low-volume; project everything.
  sessionsTable.addGlobalSecondaryIndex({
    indexName: 'match_id-index',
    partitionKey: { name: 'match_id', type: STR },
    projectionType: dynamodb.ProjectionType.ALL,
  });

  // ---- S3 frame-stream bucket --------------------------------------------
  const frameStreamBucket = new s3.Bucket(scope, 'FrameStreamBucket', {
    blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
    encryption: s3.BucketEncryption.S3_MANAGED,
    removalPolicy: cdk.RemovalPolicy.DESTROY,
    autoDeleteObjects: true,
    lifecycleRules: [
      // Frame streams are only needed for replay; expire after a season.
      { expiration: cdk.Duration.days(180) },
    ],
  });

  return {
    teamsTable,
    agentsTable,
    matchesTable,
    matchFramesTable,
    tournamentsTable,
    standingsTable,
    sessionsTable,
    frameStreamBucket,
  };
}

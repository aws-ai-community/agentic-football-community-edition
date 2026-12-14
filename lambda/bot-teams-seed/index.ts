/**
 * Task 4.2 — bot-teams seed custom resource.
 *
 * On stack Create/Update, writes the 3 bot-team registration records (name,
 * style, formation, is_ai_team, and the 5 player runtime ARNs) into the
 * `af-bot-teams` DynamoDB table so the app lists them as selectable AI
 * opponents. On Delete it is a no-op (the table is removed with the stack).
 */

import {
  DynamoDBClient,
} from '@aws-sdk/client-dynamodb';
import {
  DynamoDBDocumentClient,
  PutCommand,
} from '@aws-sdk/lib-dynamodb';

const ddb = DynamoDBDocumentClient.from(new DynamoDBClient({}));
const TABLE = process.env.BOT_TEAMS_TABLE as string;

interface CfnEvent {
  RequestType: 'Create' | 'Update' | 'Delete';
  ResourceProperties: { Registrations: string; Version: string };
  PhysicalResourceId?: string;
}

export async function handler(event: CfnEvent): Promise<{ PhysicalResourceId: string }> {
  const physicalId = 'af-bot-teams-seed';

  if (event.RequestType === 'Delete') {
    return { PhysicalResourceId: physicalId };
  }

  const registrations = JSON.parse(event.ResourceProperties.Registrations) as any[];

  for (const reg of registrations) {
    await ddb.send(
      new PutCommand({
        TableName: TABLE,
        Item: {
          team_key: reg.team_key,
          name: reg.name,
          style: reg.style,
          formation: reg.formation,
          is_ai_team: reg.is_ai_team === true,
          players: reg.players,
          updated_at: new Date().toISOString(),
        },
      }),
    );
  }

  return { PhysicalResourceId: physicalId };
}

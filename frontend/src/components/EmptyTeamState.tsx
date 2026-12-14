import Box from '@cloudscape-design/components/box';
import Button from '@cloudscape-design/components/button';
import SpaceBetween from '@cloudscape-design/components/space-between';
import { useNavigate } from 'react-router';
import { GUIDE_ROUTE, GUIDE_TITLE } from '../content/agentDeploymentGuide';

/**
 * Task 5.4 — empty-team state (Req 2.6).
 *
 * Shown when a user has not yet registered their 5 agent ARNs. Links to the
 * agent-deployment guide so a new user can go from nothing to a playable team.
 * Rendered by the Team page (Section 8) in its empty state.
 */
export function EmptyTeamState() {
  const navigate = useNavigate();
  return (
    <Box textAlign="center" padding={{ vertical: 'xl' }}>
      <SpaceBetween size="m">
        <Box variant="strong">You haven’t deployed any agents yet</Box>
        <Box variant="p" color="text-body-secondary">
          Deploy your 5 agents as Bedrock AgentCore runtimes, then paste their ARNs
          into your team slots. New to this? Follow the guide.
        </Box>
        <div>
          <Button variant="primary" onClick={() => navigate(GUIDE_ROUTE)}>
            {GUIDE_TITLE}
          </Button>
        </div>
      </SpaceBetween>
    </Box>
  );
}

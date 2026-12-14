import Box from '@cloudscape-design/components/box';
import Container from '@cloudscape-design/components/container';
import Header from '@cloudscape-design/components/header';
import SpaceBetween from '@cloudscape-design/components/space-between';
import Table from '@cloudscape-design/components/table';
import Tabs from '@cloudscape-design/components/tabs';
import Link from '@cloudscape-design/components/link';
import {
  CLI_DEPLOY_STEPS, HARNESS_DEPLOY_STEPS, IO_CONTRACT_NOTES, COMMAND_SUMMARY,
  SAMPLE_TICK_INPUT, SAMPLE_COMMAND_REPLY, GUIDE_TITLE,
  WORKSHOP_URL, WORKSHOP_LABEL, type GuideStep,
} from '../content/agentDeploymentGuide';

function StepList({ steps }: { steps: GuideStep[] }) {
  return (
    <SpaceBetween size="l">
      {steps.map((step) => (
        <div key={step.title}>
          <Box variant="h3">{step.title}</Box>
          <Box variant="p">{step.body}</Box>
        </div>
      ))}
    </SpaceBetween>
  );
}

/**
 * Task 5.4 — the player agent-deployment guide page (route: /deploy-agents).
 *
 * Renders the step-by-step deploy flow, the per-tick input/output contract, and
 * the command summary from the single-source content module. Reachable from the
 * side nav and linked from the empty-team state (Req 2.6).
 */
export function AgentDeploymentGuide() {
  return (
    <SpaceBetween size="l">
      <Container
        header={
          <Header
            variant="h1"
            description="Deploy your own 5 agents as Bedrock AgentCore runtimes, then register their ARNs."
            actions={
              <Link external href={WORKSHOP_URL}>{WORKSHOP_LABEL}</Link>
            }
          >
            {GUIDE_TITLE}
          </Header>
        }
      >
        <SpaceBetween size="l">
          <Box variant="p">
            New to building agents? Follow the{' '}
            <Link external href={WORKSHOP_URL}>{WORKSHOP_LABEL}</Link>{' '}
            for a full, guided walkthrough. Choose the path that suits you:
          </Box>
          <Tabs
            tabs={[
              {
                id: 'cli',
                label: 'CLI (local / CloudShell)',
                content: (
                  <SpaceBetween size="m">
                    <Box variant="p" color="text-body-secondary">
                      Run the deploy commands from your own machine or AWS CloudShell.
                    </Box>
                    <StepList steps={CLI_DEPLOY_STEPS} />
                  </SpaceBetween>
                ),
              },
              {
                id: 'harness',
                label: 'Harness (no local setup)',
                content: (
                  <SpaceBetween size="m">
                    <Box variant="p" color="text-body-secondary">
                      Use the workshop’s hosted in-browser environment — nothing to install.
                    </Box>
                    <StepList steps={HARNESS_DEPLOY_STEPS} />
                  </SpaceBetween>
                ),
              },
            ]}
          />
        </SpaceBetween>
      </Container>

      <Container header={<Header variant="h2">Agent input / output contract</Header>}>
        <SpaceBetween size="m">
          <ul>
            {IO_CONTRACT_NOTES.map((n, i) => (
              <li key={i}><Box variant="p">{n}</Box></li>
            ))}
          </ul>

          <Box variant="h3">Each tick your agent receives</Box>
          <Box variant="code">
            <pre style={{ whiteSpace: 'pre-wrap', margin: 0 }}>{SAMPLE_TICK_INPUT}</pre>
          </Box>

          <Box variant="h3">Your agent replies with a command array</Box>
          <Box variant="code">
            <pre style={{ whiteSpace: 'pre-wrap', margin: 0 }}>{SAMPLE_COMMAND_REPLY}</pre>
          </Box>
        </SpaceBetween>
      </Container>

      <Container header={<Header variant="h2">Available commands</Header>}>
        <Table
          variant="embedded"
          columnDefinitions={[
            { id: 'commandType', header: 'commandType', cell: (r) => r.commandType },
            { id: 'parameters', header: 'parameters', cell: (r) => r.parameters },
          ]}
          items={COMMAND_SUMMARY}
          ariaLabels={{ tableLabel: 'Available agent commands' }}
        />
      </Container>
    </SpaceBetween>
  );
}

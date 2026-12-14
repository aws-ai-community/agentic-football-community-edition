import { useState } from 'react';
import Container from '@cloudscape-design/components/container';
import Header from '@cloudscape-design/components/header';
import Box from '@cloudscape-design/components/box';
import SpaceBetween from '@cloudscape-design/components/space-between';
import Button from '@cloudscape-design/components/button';
import Alert from '@cloudscape-design/components/alert';
import { ModelSelector, type Models } from './ModelSelector';

/**
 * Task 10A.5 — post-match AI summary. The operator picks the narration model via
 * the ModelSelector (which warns before a premium/non-default model, Req 6.1.4 /
 * 8.4), then generates an overview + goal recap + coaching tip. Data access is
 * injected (`api`) so this tests offline.
 */

export interface SummaryResult {
  overview: string;
  goal_sentences: string[];
  coaching_tip: string;
  cached: boolean;
  language: string;
}

export interface SummaryPanelApi {
  listModels(): Promise<Models>;
  getSummary(matchId: string, model?: string): Promise<SummaryResult>;
}

// Low-cost default (mirrors the backend DEFAULT_MODEL); the operator may pick a
// premium model, which the ModelSelector flags with a cost warning first.
const DEFAULT_MODEL = 'us.amazon.nova-micro-v1:0';

export function SummaryPanel({ matchId, api }: { matchId: string; api: SummaryPanelApi }) {
  const [model, setModel] = useState(DEFAULT_MODEL);
  const [summary, setSummary] = useState<SummaryResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const generate = async () => {
    setBusy(true); setError(null);
    try {
      setSummary(await api.getSummary(matchId, model));
    } catch (e) {
      setError(String((e as Error).message));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Container header={<Header variant="h2" description="AI recap of the match.">Match summary</Header>}>
      <SpaceBetween size="m">
        <ModelSelector api={api} value={model} onChange={setModel} />
        <Box>
          <Button variant="primary" loading={busy} onClick={generate}>Generate summary</Button>
        </Box>
        {error && <Alert type="error" header="Could not generate the summary">{error}</Alert>}
        {summary && (
          <SpaceBetween size="s">
            <Box variant="p">{summary.overview}</Box>
            {summary.goal_sentences.length > 0 && (
              <ul>
                {summary.goal_sentences.map((g, i) => <li key={i}>{g}</li>)}
              </ul>
            )}
            {summary.coaching_tip && (
              <Box variant="p"><Box variant="strong">Coaching tip: </Box>{summary.coaching_tip}</Box>
            )}
          </SpaceBetween>
        )}
      </SpaceBetween>
    </Container>
  );
}

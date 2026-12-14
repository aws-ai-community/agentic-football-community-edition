import { useState } from 'react';
import Container from '@cloudscape-design/components/container';
import Header from '@cloudscape-design/components/header';
import SpaceBetween from '@cloudscape-design/components/space-between';
import Input from '@cloudscape-design/components/input';
import Button from '@cloudscape-design/components/button';
import Box from '@cloudscape-design/components/box';
import StatusIndicator from '@cloudscape-design/components/status-indicator';

/**
 * Task 10A.2 / Req 8.3 — coach-chat input for a running match. Sends an
 * instruction that is delivered to the player's agents via `teamChat` next tick.
 * `onSend` is injected (the container posts via afApi.postCoachChat).
 */
export function CoachChatPanel({ onSend }: { onSend: (text: string) => Promise<void> }) {
  const [text, setText] = useState('');
  const [sent, setSent] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const send = async () => {
    const t = text.trim();
    if (!t || t.length > 280) return;
    setBusy(true); setError(null);
    try {
      await onSend(t);
      setSent((s) => [...s, t]);
      setText('');
    } catch (e) {
      setError(String((e as Error).message));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Container header={<Header variant="h2">Coach chat</Header>}>
      <SpaceBetween size="s">
        <Box variant="p" color="text-body-secondary">
          Instructions reach your agents on the next decision tick.
        </Box>
        {sent.map((line, i) => (
          <Box key={i} variant="samp">▸ {line}</Box>
        ))}
        {error && <StatusIndicator type="error">{error}</StatusIndicator>}
        <SpaceBetween direction="horizontal" size="xs">
          <Input
            value={text}
            placeholder="e.g. press higher, sit deeper, shoot on sight"
            onChange={({ detail }) => setText(detail.value)}
            onKeyDown={({ detail }) => { if (detail.key === 'Enter') send(); }}
          />
          <Button variant="primary" loading={busy} disabled={!text.trim()} onClick={send}>
            Send
          </Button>
        </SpaceBetween>
      </SpaceBetween>
    </Container>
  );
}

import { useState, useEffect } from 'react';
import Modal from '@cloudscape-design/components/modal';
import Box from '@cloudscape-design/components/box';
import Button from '@cloudscape-design/components/button';
import SpaceBetween from '@cloudscape-design/components/space-between';
import Grid from '@cloudscape-design/components/grid';
import { COACH_APPEARANCE_OPTIONS } from '../services/afApi';

/**
 * Coach picker (Issue P1) — IMAGES ONLY, no text labels.
 *
 * Shows the coach portraits provisioned at deploy time
 * (served from /avatars/<Gender_Color>.png). Kept entirely separate from the
 * player avatar picker. Saves the chosen `coach_appearance` id.
 */

interface CoachPickerModalProps {
  visible: boolean;
  value: string | null;
  onDismiss: () => void;
  onConfirm: (coachAppearance: string) => void;
}

export function CoachPickerModal({ visible, value, onDismiss, onConfirm }: CoachPickerModalProps) {
  const [sel, setSel] = useState<string | null>(value);

  useEffect(() => { if (visible) setSel(value); }, [visible, value]);

  return (
    <Modal
      visible={visible}
      onDismiss={onDismiss}
      header="Choose a coach"
      footer={
        <Box float="right">
          <SpaceBetween direction="horizontal" size="xs">
            <Button variant="link" onClick={onDismiss}>Cancel</Button>
            <Button variant="primary" disabled={!sel} onClick={() => sel && onConfirm(sel)}>Use this coach</Button>
          </SpaceBetween>
        </Box>
      }
    >
      <Grid gridDefinition={COACH_APPEARANCE_OPTIONS.map(() => ({ colspan: 4 }))}>
        {COACH_APPEARANCE_OPTIONS.map((opt) => {
          const selected = opt.value === sel;
          return (
            <div
              key={opt.value}
              role="button"
              tabIndex={0}
              aria-label={opt.ariaLabel}
              aria-pressed={selected}
              onClick={() => setSel(opt.value)}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSel(opt.value); } }}
              style={{
                cursor: 'pointer',
                border: selected ? '3px solid #0972d3' : '2px solid rgba(255,255,255,0.15)',
                borderRadius: '10px',
                padding: '6px',
                backgroundColor: selected ? 'rgba(9,114,211,0.1)' : 'rgba(255,255,255,0.03)',
              }}
            >
              <img
                src={`/avatars/${opt.value}.png`}
                alt={opt.ariaLabel}
                style={{ width: '100%', height: 'auto', display: 'block', borderRadius: 6 }}
              />
            </div>
          );
        })}
      </Grid>
    </Modal>
  );
}

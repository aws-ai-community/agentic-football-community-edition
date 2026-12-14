import { useState, useEffect } from 'react';
import Modal from '@cloudscape-design/components/modal';
import Box from '@cloudscape-design/components/box';
import Button from '@cloudscape-design/components/button';
import SpaceBetween from '@cloudscape-design/components/space-between';
import Grid from '@cloudscape-design/components/grid';

/**
 * Formation picker (Issue P4).
 *
 * Replaces the plain formation dropdown with a modal that VISUALISES each
 * supported formation on a pitch, so players can see the shape rather than
 * decode "2-1-1". Kickoff coordinates mirror the engine's values
 * (lambda/engine/data/formations.json), on the canonical ±7 (x) / ±3.5 (y)
 * pitch with the HOME side defending −x.
 */

export const SUPPORTED_FORMATIONS = [
  '1-0-3', '1-1-2', '1-2-1', '2-0-2', '2-1-1', '3-0-1', '1-1-1-1', '4-0-0',
] as const;
export type Formation = typeof SUPPORTED_FORMATIONS[number];

// HOME kickoff positions {slot: [x, y]} per formation (±7 / ±3.5 pitch, GK slot 0).
const FORMATION_POSITIONS: Record<Formation, Record<number, [number, number]>> = {
  '1-0-3': { 0: [-5.5, 0.0], 1: [-4.0, 0.0], 2: [-1.2, 1.9], 3: [-1.2, 0.0], 4: [-1.2, -1.9] },
  '1-1-2': { 0: [-5.5, 0.0], 1: [-4.0, 0.0], 2: [-2.5, 0.0], 3: [-1.2, 1.8], 4: [-1.2, -1.8] },
  '1-2-1': { 0: [-5.5, 0.0], 1: [-4.0, 0.0], 2: [-2.5, 1.7], 3: [-2.5, -1.7], 4: [-1.0, 0.0] },
  '2-0-2': { 0: [-5.5, 0.0], 1: [-3.8, 1.7], 2: [-3.8, -1.7], 3: [-1.2, 1.8], 4: [-1.2, -1.8] },
  '2-1-1': { 0: [-5.5, 0.0], 1: [-3.8, 1.5], 2: [-3.8, -1.5], 3: [-2.4, 0.0], 4: [-1.0, 0.0] },
  '3-0-1': { 0: [-5.5, 0.0], 1: [-3.9, 1.9], 2: [-3.9, 0.0], 3: [-3.9, -1.9], 4: [-1.0, 0.0] },
  '1-1-1-1': { 0: [-5.5, 0.0], 1: [-4.0, 0.0], 2: [-2.9, 0.0], 3: [-1.9, 0.0], 4: [-0.9, 0.0] },
  '4-0-0': { 0: [-5.5, 0.0], 1: [-3.9, 2.2], 2: [-3.9, 0.8], 3: [-3.9, -0.8], 4: [-3.9, -2.2] },
};

const PITCH_X = 7.0;
const PITCH_Y = 3.5;

/** A small SVG pitch rendering one formation's HOME half + players. */
export function FormationPitch({ formation, width = 240 }: { formation: Formation; width?: number }) {
  const height = Math.round((width * (PITCH_Y * 2)) / (PITCH_X * 2)); // keep aspect
  // Map pitch coords (x:-7..7, y:-3.5..3.5) to SVG (0..width, 0..height).
  const toX = (x: number) => ((x + PITCH_X) / (PITCH_X * 2)) * width;
  const toY = (y: number) => ((PITCH_Y - y) / (PITCH_Y * 2)) * height;
  const positions = FORMATION_POSITIONS[formation];

  return (
    <svg width={width} height={height} role="img" aria-label={`${formation} formation`}
      style={{ display: 'block', borderRadius: 6 }}>
      <rect x={0} y={0} width={width} height={height} fill="#1b7a3e" rx={6} />
      {/* halfway line (x=0) + centre circle */}
      <line x1={toX(0)} y1={0} x2={toX(0)} y2={height} stroke="rgba(255,255,255,0.5)" strokeWidth={1} />
      <circle cx={toX(0)} cy={height / 2} r={height * 0.12} fill="none" stroke="rgba(255,255,255,0.5)" strokeWidth={1} />
      {/* HOME goal box (defends -x, left) */}
      <rect x={0} y={height * 0.3} width={width * 0.08} height={height * 0.4}
        fill="none" stroke="rgba(255,255,255,0.5)" strokeWidth={1} />
      {Object.entries(positions).map(([slot, [x, y]]) => (
        <g key={slot}>
          <circle cx={toX(x)} cy={toY(y)} r={9} fill={slot === '0' ? '#f2c14e' : '#ffffff'}
            stroke="#0d3b1e" strokeWidth={1.5} />
          <text x={toX(x)} y={toY(y) + 3} fontSize={9} textAnchor="middle" fill="#0d3b1e" fontWeight="bold">
            {slot}
          </text>
        </g>
      ))}
    </svg>
  );
}

interface FormationPickerModalProps {
  visible: boolean;
  value: string;
  onDismiss: () => void;
  onConfirm: (formation: string) => void;
}

export function FormationPickerModal({ visible, value, onDismiss, onConfirm }: FormationPickerModalProps) {
  const [selected, setSelected] = useState<Formation>((value as Formation) || '1-2-1');

  useEffect(() => {
    if (visible) setSelected(((value as Formation) in FORMATION_POSITIONS ? value : '1-2-1') as Formation);
  }, [visible, value]);

  return (
    <Modal
      visible={visible}
      onDismiss={onDismiss}
      header="Choose a formation"
      size="large"
      footer={
        <Box float="right">
          <SpaceBetween direction="horizontal" size="xs">
            <Button variant="link" onClick={onDismiss}>Cancel</Button>
            <Button variant="primary" onClick={() => onConfirm(selected)}>Use {selected}</Button>
          </SpaceBetween>
        </Box>
      }
    >
      <Grid gridDefinition={SUPPORTED_FORMATIONS.map(() => ({ colspan: 4 }))}>
        {SUPPORTED_FORMATIONS.map((f) => {
          const isSel = f === selected;
          return (
            <div
              key={f}
              role="button"
              tabIndex={0}
              aria-label={`Select ${f}`}
              aria-pressed={isSel}
              onClick={() => setSelected(f)}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSelected(f); } }}
              style={{
                cursor: 'pointer', padding: 6, borderRadius: 8,
                border: isSel ? '2px solid #0972d3' : '2px solid transparent',
                backgroundColor: isSel ? 'rgba(9,114,211,0.08)' : undefined,
              }}
            >
              <FormationPitch formation={f} width={200} />
              <Box textAlign="center" fontWeight={isSel ? 'bold' : 'normal'} margin={{ top: 'xxs' }}>{f}</Box>
            </div>
          );
        })}
      </Grid>
    </Modal>
  );
}

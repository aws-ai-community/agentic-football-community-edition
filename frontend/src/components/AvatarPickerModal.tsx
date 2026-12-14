import { useState, useEffect } from 'react';
import Modal from '@cloudscape-design/components/modal';
import Box from '@cloudscape-design/components/box';
import Button from '@cloudscape-design/components/button';
import SpaceBetween from '@cloudscape-design/components/space-between';
import Grid from '@cloudscape-design/components/grid';
import { CHARACTER_OPTIONS, SKIN_TONE_OPTIONS, type CharacterOption } from '../services/afApi';
import { RealAvatar } from './RealAvatar';

/**
 * Player appearance picker (Issue P1) — IMAGES ONLY, no text labels.
 *
 * Shows the character sprites (RealAvatar composites each character's
 * diffuse × mask with the chosen skin tone + the team kit). The player freely
 * combines any of the 6 characters with any of the skin tones. Because nothing is labelled, there's no terminology
 * to get wrong (the sensitivity concern disappears).
 */

export interface AvatarSelection {
  character: string | null;
  skin_color: string | null;
}

interface AvatarPickerModalProps {
  visible: boolean;
  title: string;                       // a11y header only
  value: AvatarSelection;
  /** Kit this player wears so the preview matches the match (GK vs outfield). */
  primary?: string;
  secondary?: string;
  onDismiss: () => void;
  onConfirm: (sel: AvatarSelection) => void;
}

function tileStyle(selected: boolean): React.CSSProperties {
  return {
    cursor: 'pointer',
    border: selected ? '3px solid #0972d3' : '2px solid rgba(255,255,255,0.15)',
    borderRadius: '10px',
    padding: '6px',
    display: 'flex',
    justifyContent: 'center',
    backgroundColor: selected ? 'rgba(9, 114, 211, 0.1)' : 'rgba(255,255,255,0.03)',
    transition: 'border-color 0.15s ease, background-color 0.15s ease',
  };
}

export function AvatarPickerModal({
  visible, title, value, primary = '#ECECEC', secondary = '#12ACEC', onDismiss, onConfirm,
}: AvatarPickerModalProps) {
  const [character, setCharacter] = useState<string | null>(value.character);
  const [skin, setSkin] = useState<string | null>(value.skin_color);

  // Re-sync when the modal is (re)opened for a different player.
  useEffect(() => {
    if (visible) { setCharacter(value.character); setSkin(value.skin_color); }
  }, [visible, value.character, value.skin_color]);

  // Choosing a character seeds its default skin if none is set yet.
  const chooseCharacter = (opt: CharacterOption) => {
    setCharacter(opt.value);
    if (!skin) setSkin(opt.defaultSkin);
  };

  const previewSkin = skin ?? '#E7B98F';

  return (
    <Modal
      visible={visible}
      onDismiss={onDismiss}
      header={title}
      footer={
        <Box float="right">
          <SpaceBetween direction="horizontal" size="xs">
            <Button variant="link" onClick={onDismiss}>Cancel</Button>
            <Button variant="primary" disabled={!character}
              onClick={() => onConfirm({ character, skin_color: skin })}>
              Use this look
            </Button>
          </SpaceBetween>
        </Box>
      }
    >
      <SpaceBetween size="l">
        {/* Large live preview (character sprite in the team kit). */}
        <Box textAlign="center">
          {character
            ? <div style={{ display: 'inline-block' }}>
                <RealAvatar character={character} skin={previewSkin} primary={primary} secondary={secondary} size={120} />
              </div>
            : <Box color="text-body-secondary" padding={{ vertical: 'l' }}>Pick a character below</Box>}
        </Box>

        {/* Character grid — the character sprites, no labels. */}
        <Grid gridDefinition={CHARACTER_OPTIONS.map(() => ({ colspan: 2 }))}>
          {CHARACTER_OPTIONS.map((opt) => {
            const selected = opt.value === character;
            return (
              <div
                key={opt.value}
                role="button"
                tabIndex={0}
                aria-label={opt.ariaLabel}
                aria-pressed={selected}
                onClick={() => chooseCharacter(opt)}
                onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); chooseCharacter(opt); } }}
                style={tileStyle(selected)}
              >
                <RealAvatar
                  character={opt.value}
                  skin={selected ? previewSkin : opt.defaultSkin}
                  primary={primary}
                  secondary={secondary}
                  size={72}
                />
              </div>
            );
          })}
        </Grid>

        {/* Skin-tone swatches — colour circles only, no labels. */}
        <SpaceBetween direction="horizontal" size="xs">
          {SKIN_TONE_OPTIONS.map((tone, i) => {
            const selected = tone === skin;
            return (
              <div
                key={tone}
                role="button"
                tabIndex={0}
                aria-label={`Skin tone ${i + 1}`}
                aria-pressed={selected}
                onClick={() => setSkin(tone)}
                onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSkin(tone); } }}
                style={{
                  width: 32, height: 32, borderRadius: '50%', cursor: 'pointer',
                  background: tone,
                  border: selected ? '3px solid #0972d3' : '2px solid rgba(255,255,255,0.3)',
                }}
              />
            );
          })}
        </SpaceBetween>
      </SpaceBetween>
    </Modal>
  );
}

import { useEffect, useState } from 'react';
import FormField from '@cloudscape-design/components/form-field';
import Select from '@cloudscape-design/components/select';
import Alert from '@cloudscape-design/components/alert';
import SpaceBetween from '@cloudscape-design/components/space-between';

/**
 * Task 10A.5 — model picker for narration/summary that warns about cost before
 * an operator selects a premium (non-default) model (Req 6.1.4 / 8.4).
 *
 * The default model is low-cost; premium models cost more per match. The list +
 * cost note come from the backend (`GET /narration/models`), so the warning
 * text stays in sync with the server. Data access is injected (`api`) so this
 * tests offline; the selector is otherwise pure/controlled (`value`/`onChange`).
 */

export interface Models {
  default: string;
  premium: string[];
  cost_note: string;
}

export interface ModelSelectorApi {
  listModels(): Promise<Models>;
}

/** True when the chosen model is anything other than the low-cost default. */
export function isPremiumSelection(modelId: string, models: Models | null): boolean {
  if (!models) return false;
  if (modelId === models.default) return false;
  return models.premium.includes(modelId) || modelId !== models.default;
}

export interface ModelSelectorProps {
  api: ModelSelectorApi;
  value: string;
  onChange: (modelId: string) => void;
  label?: string;
}

export function ModelSelector({ api, value, onChange, label = 'Narration model' }: ModelSelectorProps) {
  const [models, setModels] = useState<Models | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const m = await api.listModels();
        if (!cancelled) setModels(m);
      } catch {
        if (!cancelled) setModels(null);
      }
    })();
    return () => { cancelled = true; };
  }, [api]);

  const allModels = models ? [models.default, ...models.premium] : [value];
  const options = allModels.map((id) => ({
    label: id,
    value: id,
    description: models && id === models.default ? 'Low-cost default' : 'Premium — costs more per match',
  }));
  const premium = isPremiumSelection(value, models);

  return (
    <SpaceBetween size="xs">
      <FormField label={label} description={models?.cost_note}>
        <Select
          ariaLabel={label}
          selectedOption={{ label: value, value }}
          options={options}
          onChange={({ detail }) => onChange(detail.selectedOption.value!)}
        />
      </FormField>
      {premium && (
        <Alert type="warning" header="Premium model selected">
          {models
            ? `${value} is a premium model and will cost more per match. The low-cost default (${models.default}) is recommended.`
            : `${value} may cost more per match.`}
        </Alert>
      )}
    </SpaceBetween>
  );
}

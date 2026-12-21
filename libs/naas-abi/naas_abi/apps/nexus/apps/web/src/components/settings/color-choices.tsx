'use client';

import { useFormatter, useTranslations } from 'next-intl';
import { Brush, Check } from 'lucide-react';
import { MIN_ACCENT_CONTRAST, accentProblem } from '@/lib/accent-contrast';
import { cn } from '@/lib/utils';

export interface ColorChoice {
  name: string;
  value: string;
}

const SELECTED_RING = 'ring-2 ring-foreground ring-offset-2 ring-offset-background';
const HEX = /^#[0-9a-f]{6}$/i;

const same = (a: string, b: string) => a.toLowerCase() === b.toLowerCase();

/**
 * A row of color swatches, with an optional custom color: the color picker of the settings
 * pages (Workspace › General › Colors, Platform › General › Colors). The selected swatch
 * carries a check; a value among none of them selects the custom one.
 */
export function ColorChoices({
  choices,
  value,
  onChange,
  custom = false,
  disabled = false,
  size = 18,
  accent = false,
}: {
  choices: ColorChoice[];
  /** The color chosen, `#rrggbb`. */
  value: string;
  onChange: (color: string) => void;
  /** Offer any color through the browser's color picker. */
  custom?: boolean;
  disabled?: boolean;
  /** The check's size. */
  size?: number;
  /** An accent: say when the color is too light to read on white, and offer a darker one. */
  accent?: boolean;
}) {
  const t = useTranslations('settings.workspace.shared.colorChoices');
  const isCustom = !choices.some((c) => same(c.value, value));
  const problem = accent ? accentProblem(value) : null;
  return (
    <div className="space-y-2">
    <div className="flex flex-wrap gap-3">
      {choices.map((color) => {
        const selected = same(value, color.value);
        return (
          <button
            key={color.value}
            type="button"
            onClick={() => onChange(color.value)}
            disabled={disabled}
            aria-pressed={selected}
            aria-label={color.name}
            data-color-choice={color.value}
            className={cn(
              'flex h-10 w-10 items-center justify-center transition-transform hover:scale-110 disabled:cursor-not-allowed disabled:hover:scale-100',
              selected && SELECTED_RING
            )}
            style={{ backgroundColor: color.value }}
            title={color.name}
          >
            {selected && <Check size={size} className="text-white" />}
          </button>
        );
      })}

      {custom && (
        <div className="relative">
          <input
            type="color"
            value={HEX.test(value) ? value : '#000000'}
            onChange={(e) => onChange(e.target.value)}
            disabled={disabled}
            className="absolute inset-0 h-10 w-10 cursor-pointer opacity-0 disabled:cursor-not-allowed"
            title={t('custom')}
            aria-label={t('custom')}
          />
          <div
            className={cn(
              'flex h-10 w-10 items-center justify-center border-2 border-dashed border-muted-foreground/50',
              isCustom && SELECTED_RING
            )}
            style={{ backgroundColor: isCustom ? value : 'transparent' }}
          >
            {isCustom ? <Check size={size} className="text-white" /> : <Brush size={16} className="text-muted-foreground" />}
          </div>
        </div>
      )}
    </div>
    {problem && (
      <AccentTooLight color={value} ratio={problem.ratio} suggestion={problem.suggestion} onUse={onChange} disabled={disabled} />
    )}
    </div>
  );
}

/** A pale accent: its contrast on white, and the darker one of the same hue to use instead. */
export function AccentTooLight({
  color,
  ratio,
  suggestion,
  onUse,
  disabled = false,
}: {
  color: string;
  ratio: number;
  suggestion: string;
  onUse: (color: string) => void;
  disabled?: boolean;
}) {
  const t = useTranslations('settings.workspace.shared.colorChoices');
  const format = useFormatter();
  return (
    <p role="alert" data-accent-too-light={color} className="flex flex-wrap items-center gap-2 text-xs text-destructive">
      <span>
        {t('tooLight', {
          color,
          ratio: format.number(ratio, { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
          min: format.number(MIN_ACCENT_CONTRAST),
        })}
      </span>
      <button
        type="button"
        onClick={() => onUse(suggestion)}
        disabled={disabled}
        data-accent-suggestion={suggestion}
        className="inline-flex items-center gap-1.5 border border-border px-2 py-0.5 text-foreground hover:bg-muted disabled:cursor-not-allowed"
      >
        <span className="h-3 w-3" style={{ backgroundColor: suggestion }} />
        {t('use', { color: suggestion })}
      </button>
    </p>
  );
}

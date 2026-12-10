'use client';

import { Brush, Check } from 'lucide-react';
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
}) {
  const isCustom = !choices.some((c) => same(c.value, value));
  return (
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
            title="Custom color"
            aria-label="Custom color"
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
  );
}

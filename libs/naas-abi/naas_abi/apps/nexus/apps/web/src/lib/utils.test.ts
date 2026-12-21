import { describe, expect, it } from 'vitest';
import { TYPE_SCALE } from './type-scale';
import { cn } from './utils';

describe('cn', () => {
  it.each(Object.keys(TYPE_SCALE))('keeps text-%s beside a text colour, either way round', (size) => {
    expect(cn(`text-${size}`, 'text-muted-foreground')).toBe(`text-${size} text-muted-foreground`);
    expect(cn('text-destructive', `text-${size}`)).toBe(`text-destructive text-${size}`);
  });

  it.each(Object.keys(TYPE_SCALE))('lets a later font size replace text-%s, and the reverse', (size) => {
    expect(cn(`text-${size}`, 'text-sm')).toBe('text-sm');
    expect(cn('text-xs', `text-${size}`)).toBe(`text-${size}`);
  });
});

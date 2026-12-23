'use client';

import { useLocale } from 'next-intl';
import { localeDirection, type Direction } from './direction';

/**
 * The page's direction, for the code that must know it: placing a box from the pointer or from an
 * element's rectangle, a keyboard arrow that means "next", a canvas. Layout itself needs no hook:
 * logical classes (`ms-`, `pe-`, `start-`, `text-start`) follow `<html dir>` (src/i18n/README.md,
 * "Right to left").
 */
export function useDirection(): Direction {
  return localeDirection(useLocale());
}

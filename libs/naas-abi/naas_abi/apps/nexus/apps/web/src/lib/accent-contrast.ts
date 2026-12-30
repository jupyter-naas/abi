/**
 * Is an accent color readable? The accent is drawn as text and icons on light surfaces and
 * as the background of white labels, so it needs WCAG AA contrast (4.5:1) on white. The API
 * refuses a new accent below it (`core/accent_contrast.py`, same rule and same suggestion).
 */

export const MIN_ACCENT_CONTRAST = 4.5;

const HEX = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i;

type Rgb = [number, number, number];

function toRgb(color: string): Rgb | null {
  const match = HEX.exec(color.trim());
  if (!match) return null;
  let digits = match[1];
  if (digits.length === 3) digits = digits.split('').map((c) => c + c).join('');
  return [0, 2, 4].map((i) => parseInt(digits.slice(i, i + 2), 16)) as Rgb;
}

function luminance([r, g, b]: Rgb): number {
  const channel = (value: number) => {
    const v = value / 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

const onWhite = (rgb: Rgb) => 1.05 / (luminance(rgb) + 0.05);

/** The WCAG contrast ratio of a #rgb / #rrggbb color on white; null for anything else. */
export function contrastOnWhite(color: string): number | null {
  const rgb = toRgb(color);
  return rgb ? onWhite(rgb) : null;
}

/** The text on a surface of this color, as HSL parts for `--primary-foreground`: white where it reads (4.5:1), else ink. */
export function foregroundOn(color: string): string {
  const ratio = contrastOnWhite(color);
  return ratio === null || ratio >= MIN_ACCENT_CONTRAST ? '0 0% 100%' : '240 6% 10%';
}

function toHsl([r, g, b]: Rgb): [number, number, number] {
  const [rr, gg, bb] = [r / 255, g / 255, b / 255];
  const max = Math.max(rr, gg, bb);
  const min = Math.min(rr, gg, bb);
  const l = (max + min) / 2;
  if (max === min) return [0, 0, l];
  const d = max - min;
  const s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
  let h = max === rr ? (gg - bb) / d + (gg < bb ? 6 : 0) : max === gg ? (bb - rr) / d + 2 : (rr - gg) / d + 4;
  h /= 6;
  return [h, s, l];
}

function fromHsl([h, s, l]: [number, number, number]): Rgb {
  if (s === 0) return [l, l, l].map((v) => Math.round(v * 255)) as Rgb;
  const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
  const p = 2 * l - q;
  const f = (t: number) => {
    if (t < 0) t += 1;
    if (t > 1) t -= 1;
    if (t < 1 / 6) return p + (q - p) * 6 * t;
    if (t < 1 / 2) return q;
    if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6;
    return p;
  };
  return [f(h + 1 / 3), f(h), f(h - 1 / 3)].map((v) => Math.round(v * 255)) as Rgb;
}

/**
 * The color itself when readable, else the same hue and saturation made darker (HSL
 * lightness lowered) until it reaches MIN_ACCENT_CONTRAST. Null for a non-hex color.
 */
export function readableAccent(color: string): string | null {
  let rgb = toRgb(color);
  if (!rgb) return null;
  const [h, s, start] = toHsl(rgb);
  let l = start;
  while (onWhite(rgb) < MIN_ACCENT_CONTRAST && l > 0) {
    l = Math.max(0, l - 0.005);
    rgb = fromHsl([h, s, l]);
  }
  return '#' + rgb.map((v) => v.toString(16).padStart(2, '0')).join('').toUpperCase();
}

/** Why an accent cannot be used (its ratio and a darker one to use), or null when it can. */
export function accentProblem(color: string | null | undefined): { ratio: number; suggestion: string } | null {
  if (!color) return null;
  const ratio = contrastOnWhite(color);
  if (ratio === null || ratio >= MIN_ACCENT_CONTRAST) return null;
  return { ratio, suggestion: readableAccent(color) as string };
}

/** The choices an accent may take: the readable ones only. */
export function readableAccentChoices<T extends { value: string }>(choices: T[]): T[] {
  return choices.filter((choice) => !accentProblem(choice.value));
}

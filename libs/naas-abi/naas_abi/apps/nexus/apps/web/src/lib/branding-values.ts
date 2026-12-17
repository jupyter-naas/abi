/**
 * Branding values the web app writes into CSS and a `<link rel="stylesheet">`.
 *
 * An organization's admins set its login page's colours, sizes, font and images, and
 * the platform's operator the tenant's. The API refuses a malformed value when it is
 * stored (`api/app/core/branding_values.py`); the web app checks again when it reads
 * one, so a value stored before that check (or by a seed) never reaches a page
 * (#904, G8). The rules are the API's:
 *
 * - a colour is a hex, `rgb()`/`hsl()` of numbers, or a colour keyword;
 * - a length is one to four numbers with a unit;
 * - a font family is names and quotes;
 * - a font stylesheet is an `https` URL of Google Fonts or Typekit;
 * - an image is an `http(s)` URL, a path of this site or a module asset path, with no
 *   character that ends a CSS `url()`.
 */

/** Hosts a font stylesheet may come from (the page's CSP `style-src` names them too). */
export const FONT_STYLESHEET_HOSTS = ['fonts.googleapis.com', 'use.typekit.net'] as const;

const NUMBER = '[0-9]+(?:\\.[0-9]+)?';
const LENGTH = `${NUMBER}(?:px|rem|em|%|vw|vh|ch)?`;
const COLOR = new RegExp(
  '^(?:#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})' +
    '|(?:rgb|rgba|hsl|hsla)\\(\\s*[0-9.%,\\s/+-]+\\)' +
    '|[a-zA-Z]{3,30})$',
  'i',
);
const LENGTHS = new RegExp(`^${LENGTH}(?:\\s+${LENGTH}){0,3}$`);
const FONT_FAMILY = /^[A-Za-z0-9 ,'"_-]{1,200}$/;
const URL_UNSAFE = /[\s"'()\\<>`]/;
const MODULE_ASSET_PATH = /^[A-Za-z0-9_][A-Za-z0-9_./-]*$/;
const MAX_URL = 2000;

type Maybe = string | null | undefined;

export function safeCssColor(value: Maybe): string | undefined {
  return value && COLOR.test(value.trim()) ? value : undefined;
}

export function safeCssLength(value: Maybe): string | undefined {
  return value && LENGTHS.test(value.trim()) ? value : undefined;
}

export function safeFontFamily(value: Maybe): string | undefined {
  return value && FONT_FAMILY.test(value.trim()) ? value : undefined;
}

export function safeFontStylesheetUrl(value: Maybe): string | undefined {
  if (!value || value.length > MAX_URL || URL_UNSAFE.test(value)) return undefined;
  try {
    const url = new URL(value);
    const host = (FONT_STYLESHEET_HOSTS as readonly string[]).includes(url.hostname);
    if (url.protocol !== 'https:' || !host || url.port || url.username || url.password) return undefined;
    // `new URL` accepts `https:fonts.googleapis.com/...`: the value itself must say `https://`.
    return value.startsWith('https://') ? value : undefined;
  } catch {
    return undefined;
  }
}

export function safeImageUrl(value: Maybe): string | undefined {
  if (!value || value.length > MAX_URL || URL_UNSAFE.test(value) || value.startsWith('//')) return undefined;
  if (value.startsWith('/')) return value;
  if (/^https?:\/\//i.test(value)) {
    try {
      return new URL(value).hostname ? value : undefined;
    } catch {
      return undefined;
    }
  }
  if (value.includes(':') || value.split('/').includes('..') || !MODULE_ASSET_PATH.test(value)) return undefined;
  return value;
}

const CHECKS: Record<string, (value: Maybe) => string | undefined> = {
  primary_color: safeCssColor,
  accent_color: safeCssColor,
  background_color: safeCssColor,
  sidebar_color: safeCssColor,
  login_card_color: safeCssColor,
  login_text_color: safeCssColor,
  login_input_color: safeCssColor,
  login_card_max_width: safeCssLength,
  login_card_padding: safeCssLength,
  login_border_radius: safeCssLength,
  font_family: safeFontFamily,
  font_url: safeFontStylesheetUrl,
  logo_url: safeImageUrl,
  logo_rectangle_url: safeImageUrl,
  secondary_logo_url: safeImageUrl,
  login_bg_image_url: safeImageUrl,
  background_image_url: safeImageUrl,
};

/**
 * An organization, workspace or tenant answer without the branding fields that fail
 * their check (as if they were not set: the page's defaults apply); other fields are
 * left as they are.
 */
export function safeBranding<T extends Record<string, unknown>>(answer: T): T {
  if (!answer || typeof answer !== 'object') return answer;
  const out: Record<string, unknown> = { ...answer };
  for (const [field, check] of Object.entries(CHECKS)) {
    const value = out[field];
    if (typeof value === 'string' && value !== '' && check(value) === undefined) delete out[field];
  }
  return out as T;
}

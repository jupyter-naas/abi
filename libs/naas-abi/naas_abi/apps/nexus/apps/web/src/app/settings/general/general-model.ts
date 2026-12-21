/**
 * Platform Settings › General: the site's identity, as `GET /api/tenant` answers it
 * (the `tenant:` block of the configuration). No React: the middleware reads the path. The
 * colors a platform admin sets over it are `colors-model.ts`'s.
 */

export const PLATFORM_GENERAL_PATH = '/settings/general';

/** What `GET /api/tenant` answers (the fields this page shows). */
export interface SiteIdentity {
  name?: string | null;
  /** The platform's domain (`tenant.domain`). */
  domain?: string | null;
  /** Where new graphs and ontologies are named: `https://ontology.<domain>/` unless configured. */
  ontology_namespace?: string | null;
  tab_title: string;
  favicon_url?: string | null;
  og_title?: string | null;
  og_description?: string | null;
  og_image_url?: string | null;
  logo_url?: string | null;
  logo_rectangle_url?: string | null;
  logo_emoji?: string | null;
  /** The effective colors: the platform's own, else the configuration's. */
  primary_color: string;
  accent_color: string;
  /** The configuration's (`tenant.primary_color`, `tenant.accent_color`): what a reset gives. */
  configured_primary_color?: string | null;
  configured_accent_color?: string | null;
  /** Whether the platform's own colors take over the configuration's. */
  colors_customized?: boolean;
  background_color: string;
  font_family?: string | null;
  login_card_max_width: string;
  login_card_padding: string;
  login_card_color: string;
  login_text_color?: string | null;
  login_input_color: string;
  login_border_radius: string;
  login_bg_image_url?: string | null;
  show_terms_footer: boolean;
  show_powered_by: boolean;
  login_footer_text?: string | null;
}

export type SiteValue =
  | { kind: 'text'; text: string }
  | { kind: 'url'; url: string }
  | { kind: 'image'; url: string }
  | { kind: 'color'; color: string }
  | { kind: 'flag'; on: boolean }
  | { kind: 'unset' };

export interface SiteRow {
  /**
   * The key under `tenant:` in the configuration, or null for what the deployment decides
   * (the addresses, and the ontology namespace, which follows `tenant.domain`).
   */
  key: string | null;
  /** Names the row on the page (`settings.platform.general.rows`). */
  id: SiteRowId;
  value: SiteValue;
}

export type SiteRowId =
  | 'name'
  | 'domain'
  | 'tabTitle'
  | 'favicon'
  | 'ogTitle'
  | 'ogDescription'
  | 'ogImage'
  | 'logo'
  | 'logoWide'
  | 'emoji'
  | 'backgroundColor'
  | 'cardColor'
  | 'textColor'
  | 'fieldColor'
  | 'cornerRadius'
  | 'cardWidth'
  | 'cardPadding'
  | 'font'
  | 'backgroundImage'
  | 'footerText'
  | 'termsLine'
  | 'poweredByLine'
  | 'webAddress'
  | 'apiAddress'
  | 'ontologyNamespace';

/** A section, titled by the page from its id (`settings.platform.general.sections`). */
export interface SiteSection {
  id: 'identity' | 'logo' | 'sign-in' | 'addresses';
  rows: SiteRow[];
}

function text(value: string | null | undefined): SiteValue {
  const trimmed = value?.trim();
  return trimmed ? { kind: 'text', text: trimmed } : { kind: 'unset' };
}

function image(value: string | null | undefined): SiteValue {
  const trimmed = value?.trim();
  return trimmed ? { kind: 'image', url: trimmed } : { kind: 'unset' };
}

function color(value: string | null | undefined): SiteValue {
  const trimmed = value?.trim();
  return trimmed ? { kind: 'color', color: trimmed } : { kind: 'unset' };
}

function px(value: string | null | undefined): SiteValue {
  const trimmed = value?.trim();
  if (!trimmed) return { kind: 'unset' };
  return { kind: 'text', text: /^\d+$/.test(trimmed) ? `${trimmed}px` : trimmed };
}

/** The site's name: the configured one, else the tab title. */
export function siteName(site: Pick<SiteIdentity, 'name' | 'tab_title'>): string {
  return site.name?.trim() || site.tab_title.trim();
}

/**
 * The page's sections, in the order an administrator reads them: who the site is,
 * its logo, the sign-in page, and where it is reached. `webAddress` and `apiAddress`
 * are what the browser uses, which the deployment decides. The ontology namespace is
 * an IRI prefix, not a page: it shows as text.
 */
export function siteIdentitySections(
  site: SiteIdentity,
  { webAddress, apiAddress }: { webAddress: string; apiAddress: string }
): SiteSection[] {
  return [
    {
      id: 'identity',
      rows: [
        { key: 'name', id: 'name', value: site.name?.trim() ? text(site.name) : { kind: 'unset' } },
        { key: 'domain', id: 'domain', value: text(site.domain) },
        { key: 'tab_title', id: 'tabTitle', value: text(site.tab_title) },
        { key: 'favicon_url', id: 'favicon', value: image(site.favicon_url) },
        { key: 'og_title', id: 'ogTitle', value: text(site.og_title) },
        { key: 'og_description', id: 'ogDescription', value: text(site.og_description) },
        { key: 'og_image_url', id: 'ogImage', value: image(site.og_image_url) },
      ],
    },
    {
      id: 'logo',
      rows: [
        { key: 'logo_url', id: 'logo', value: image(site.logo_url) },
        { key: 'logo_rectangle_url', id: 'logoWide', value: image(site.logo_rectangle_url) },
        { key: 'logo_emoji', id: 'emoji', value: text(site.logo_emoji) },
      ],
    },
    {
      id: 'sign-in',
      rows: [
        { key: 'background_color', id: 'backgroundColor', value: color(site.background_color) },
        { key: 'login_card_color', id: 'cardColor', value: color(site.login_card_color) },
        { key: 'login_text_color', id: 'textColor', value: color(site.login_text_color) },
        { key: 'login_input_color', id: 'fieldColor', value: color(site.login_input_color) },
        { key: 'login_border_radius', id: 'cornerRadius', value: px(site.login_border_radius) },
        { key: 'login_card_max_width', id: 'cardWidth', value: text(site.login_card_max_width) },
        { key: 'login_card_padding', id: 'cardPadding', value: text(site.login_card_padding) },
        { key: 'font_family', id: 'font', value: text(site.font_family) },
        { key: 'login_bg_image_url', id: 'backgroundImage', value: image(site.login_bg_image_url) },
        { key: 'login_footer_text', id: 'footerText', value: text(site.login_footer_text) },
        { key: 'show_terms_footer', id: 'termsLine', value: { kind: 'flag', on: site.show_terms_footer } },
        { key: 'show_powered_by', id: 'poweredByLine', value: { kind: 'flag', on: site.show_powered_by } },
      ],
    },
    {
      id: 'addresses',
      rows: [
        { key: null, id: 'webAddress', value: webAddress ? { kind: 'url', url: webAddress } : { kind: 'unset' } },
        { key: null, id: 'apiAddress', value: apiAddress ? { kind: 'url', url: apiAddress } : { kind: 'unset' } },
        { key: null, id: 'ontologyNamespace', value: text(site.ontology_namespace) },
      ],
    },
  ];
}


import { msg, type Text } from '@/i18n/message';
export type SlidesTemplateSlide = {
  index: number;
  id?: string | null;
  eyebrow: string;
  title: string;
};

export type SlidesTemplateAsset = {
  name: string;
  kind: string;
};

export type SlidesSeedTemplate = {
  id: string;
  /** Namespace the id is prefixed with. Open set: sources are configured. */
  source?: string;
  /** Tree the seed was read from, for support questions. */
  origin?: string;
  name: string;
  description: string;
  preview_bg: string;
  preview_panel: string;
  preview_accent: string;
  preview_ink: string;
  slides: SlidesTemplateSlide[];
  assets: SlidesTemplateAsset[];
  /** True on the row the server uses for a plain New Presentation click. */
  is_default?: boolean;
};

/**
 * Which source a seed came from, as the API reported it.
 *
 * Falls back to the prefix on the id, and to '' for a bare id, which is what
 * a deck created before namespaces existed still carries. No default source
 * name here: the set of sources is configuration, and guessing one would put
 * a wrong label on a real template.
 */
export function templateNamespace(template: Pick<SlidesSeedTemplate, 'id' | 'source'>): string {
  const explicit = (template.source || '').trim();
  if (explicit) return explicit;
  const cut = template.id.indexOf('/');
  return cut > 0 ? template.id.slice(0, cut) : '';
}

/**
 * Whether the catalog draws on more than one source.
 *
 * The picker uses this to decide whether to insert section headings (ABI,
 * then each configured source). It does not prefix each row with `source/`.
 */
export function templateNamespacesAreAmbiguous(
  templates: Pick<SlidesSeedTemplate, 'id' | 'source'>[],
): boolean {
  const seen = new Set(templates.map(templateNamespace).filter(Boolean));
  return seen.size > 1;
}

const NAMESPACE_HEADINGS: Record<string, string> = {
  abi: 'ABI',
};

/** Human heading for a source slug. Unknown slugs are title-cased. */
export function templateNamespaceLabel(namespace: string): string {
  const key = namespace.trim().toLowerCase();
  if (!key) return '';
  const known = NAMESPACE_HEADINGS[key];
  if (known) return known;
  return key
    .split(/[-_]/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(' ');
}

export type SlidesTemplateMenuRow =
  | { kind: 'heading'; id: string; label: string }
  | { kind: 'template'; id: string; label: string; swatch?: string };

/**
 * The template a New Presentation click uses: the one asked for, else the row the
 * server flags as its default, else the first row. Undefined lets the server
 * decide (no catalog yet). No template id is named here: the default is a setting.
 */
export function resolveSlidesTemplateId(
  templates: Array<Pick<SlidesSeedTemplate, 'id'> & { is_default?: boolean }>,
  explicit?: string | null,
): string | undefined {
  const wanted = (explicit || '').trim();
  if (wanted) return wanted;
  const flagged = templates.find((row) => row.is_default && (row.id || '').trim());
  if (flagged) return flagged.id;
  return templates.map((row) => (row.id || '').trim()).find(Boolean);
}

export type SlidesHomeTemplateCard = {
  id: string;
  /** A template's own name, or Blank's (a message of the catalog). */
  label: Text;
  blank?: boolean;
};

/**
 * Home-page template strip: Blank first, then the catalog in source order.
 *
 * Blank is the default template (an empty id, the server's default, before the
 * catalog loads). Labels stay human names; no `source/` prefixes.
 */
export function slidesHomeTemplateCards(
  templates: Array<Pick<SlidesSeedTemplate, 'id' | 'name'> & { is_default?: boolean }>,
): SlidesHomeTemplateCard[] {
  const blankId = resolveSlidesTemplateId(templates) ?? '';
  const seen = new Set<string>([blankId, templateStem(blankId)]);
  const cards: SlidesHomeTemplateCard[] = [
    { id: blankId, label: msg('documents.office.templates.blank'), blank: true },
  ];

  for (const template of templates) {
    const stem = templateStem(template.id);
    if (seen.has(template.id) || seen.has(stem)) continue;
    cards.push({ id: template.id, label: template.name });
    seen.add(template.id);
    seen.add(stem);
  }
  return cards;
}

/**
 * Rows for the New Slides picker: human names only.
 *
 * When more than one source is present, a heading is inserted ahead of each
 * group. Template ids stay on the row so create still sends the real catalog
 * id (`acme/industry-v2`).
 */
export function slidesTemplateMenuRows(
  templates: Array<
    Pick<SlidesSeedTemplate, 'id' | 'source' | 'name'> &
      Partial<Pick<SlidesSeedTemplate, 'preview_accent' | 'preview_bg'>>
  >,
): SlidesTemplateMenuRow[] {
  if (templates.length === 0) return [];
  const showHeadings = templateNamespacesAreAmbiguous(templates);
  if (!showHeadings) {
    return templates.map((template) => ({
      kind: 'template' as const,
      id: template.id,
      label: template.name,
      swatch: template.preview_accent || template.preview_bg,
    }));
  }

  const groups = new Map<string, typeof templates>();
  for (const template of templates) {
    const ns = templateNamespace(template);
    const list = groups.get(ns) ?? [];
    list.push(template);
    if (!groups.has(ns)) groups.set(ns, list);
  }

  const rows: SlidesTemplateMenuRow[] = [];
  for (const [ns, items] of groups) {
    const heading = templateNamespaceLabel(ns);
    if (heading) {
      rows.push({ kind: 'heading', id: `heading:${ns}`, label: heading });
    }
    for (const template of items) {
      rows.push({
        kind: 'template',
        id: template.id,
        label: template.name,
        swatch: template.preview_accent || template.preview_bg,
      });
    }
  }
  return rows;
}

/** Sidebar line: eyebrow plus section title from the seed outline. */
export function templateSlideLabel(slide: Pick<SlidesTemplateSlide, 'eyebrow' | 'title'>): Text {
  const eyebrow = (slide.eyebrow || '').trim();
  const title = (slide.title || '').trim();
  if (eyebrow && title && eyebrow.toLowerCase() !== title.toLowerCase()) {
    return msg('documents.office.templates.partLabel', { eyebrow, title });
  }
  return title || eyebrow || msg('slides.templates.untitledSlide');
}

export function templateAssetLabel(asset: Pick<SlidesTemplateAsset, 'name' | 'kind'>): Text {
  const name = (asset.name || '').trim();
  if (asset.kind === 'embedded') {
    return name
      ? msg('documents.office.templates.embeddedAsset', { name })
      : msg('documents.office.templates.embeddedUnnamed');
  }
  return name || msg('documents.office.templates.asset');
}

export type SlidesTemplatePreview = Pick<
  SlidesSeedTemplate,
  'preview_bg' | 'preview_panel' | 'preview_accent' | 'preview_ink'
>;

export const DEFAULT_TEMPLATE_PREVIEW: SlidesTemplatePreview = {
  preview_bg: '#f4f4f4',
  preview_panel: '#ffffff',
  preview_accent: '#0072ce',
  preview_ink: '#2d2d2d',
};

function templateStem(id: string): string {
  const cut = id.lastIndexOf('/');
  return cut >= 0 ? id.slice(cut + 1) : id;
}

/** Catalog preview colors for a project template_id, or the seed defaults. */
export function templatePreviewColors(
  templateId: string | null | undefined,
  templates: Array<Pick<SlidesSeedTemplate, 'id'> & Partial<SlidesTemplatePreview>>,
): SlidesTemplatePreview {
  const wanted = (templateId || '').trim();
  const row = wanted
    ? templates.find((item) => {
        const id = (item.id || '').trim();
        return id === wanted || templateStem(id) === wanted || templateStem(id) === templateStem(wanted);
      })
    : undefined;
  return {
    preview_bg: row?.preview_bg || DEFAULT_TEMPLATE_PREVIEW.preview_bg,
    preview_panel: row?.preview_panel || DEFAULT_TEMPLATE_PREVIEW.preview_panel,
    preview_accent: row?.preview_accent || DEFAULT_TEMPLATE_PREVIEW.preview_accent,
    preview_ink: row?.preview_ink || DEFAULT_TEMPLATE_PREVIEW.preview_ink,
  };
}

/**
 * Catalog name for a project.json template_id.
 *
 * Returns null when the id is empty or not in the catalog. Never invents a
 * name and never falls back on the default template.
 */
export function templateDisplayName(
  templateId: string | null | undefined,
  templates: Array<Pick<SlidesSeedTemplate, 'id' | 'name'>>,
): string | null {
  const wanted = (templateId || '').trim();
  if (!wanted) return null;
  const row = templates.find((item) => {
    const id = (item.id || '').trim();
    return id === wanted || templateStem(id) === wanted || templateStem(id) === templateStem(wanted);
  });
  const name = (row?.name || '').trim();
  return name || null;
}

import { msg } from '@/i18n/message';
import { officeApiError } from '@/components/office/office-page';
import { authFetch } from '@/stores/auth';
import { slidesApiErrorMessage } from '@/lib/create-slides-project';
import type { DeckDocument } from '@/lib/slides-deck';

export type SlideLayout = 'cover' | 'section-divider' | 'content';

export type SlideOutlineItem = {
  index: number;
  id: string | null;
  title: string;
  layout: SlideLayout;
};

export type SlideMutationResult = {
  ok: boolean;
  section_index: number;
  section_count: number;
  ids?: Array<string | null>;
  html?: string;
  slides?: SlideOutlineItem[];
  /** A deck on layouts: deck.json as saved, and its commit (the next save's base). */
  document?: DeckDocument | null;
  commit_sha?: string | null;
};

const SECTION_RE = /<section\b([^>]*)>([\s\S]*?)<\/section>/gi;
const ID_RE = /\bid\s*=\s*["']([^"']+)["']/i;
// A deck on layouts names each slide by its deck.json id (#2207).
const SLIDE_ID_RE = /\bdata-slide-id\s*=\s*["']([^"']+)["']/i;
const TITLE_SLOT_RE =
  /<div\b[^>]*data-slot=["']title["'][^>]*>\s*<h[1-3]\b[^>]*>([\s\S]*?)<\/h[1-3]>/i;
const CLASS_RE = /\bclass\s*=\s*["']([^"']+)["']/i;
const LAYOUT_RE = /\bdata-layout\s*=\s*["']([^"']+)["']/i;
const H1_RE = /<h1\b[^>]*>([\s\S]*?)<\/h1>/i;
const DIVIDER_TITLE_RE =
  /<div\b[^>]*class=["'][^"']*\bdivider-title\b[^"']*["'][^>]*>([\s\S]*?)<\/div>/i;
const TAG_RE = /<[^>]+>/g;

function stripTags(raw: string): string {
  return raw.replace(TAG_RE, '').replace(/\s+/g, ' ').trim();
}

function decodeEntities(raw: string): string {
  return raw
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'");
}

export function slideLayoutFromAttrs(attrs: string): SlideLayout {
  const layout = LAYOUT_RE.exec(attrs || '')?.[1]?.trim().toLowerCase();
  if (layout === 'cover' || layout === 'section-divider' || layout === 'content') {
    return layout;
  }
  if (layout === 'blank') return 'content';
  if (layout === 'divider' || layout === 'section') return 'section-divider';
  const classes = (CLASS_RE.exec(attrs || '')?.[1] || '').toLowerCase().split(/\s+/);
  if (classes.includes('cover')) return 'cover';
  if (classes.includes('section-divider')) return 'section-divider';
  return 'content';
}

export function parseSlidesOutline(html: string): SlideOutlineItem[] {
  if (!html) return [];
  SECTION_RE.lastIndex = 0;
  const slides: SlideOutlineItem[] = [];
  let match: RegExpExecArray | null;
  while ((match = SECTION_RE.exec(html))) {
    const attrs = match[1] || '';
    const body = match[2] || '';
    const h1 = TITLE_SLOT_RE.exec(body)?.[1] ?? H1_RE.exec(body)?.[1];
    const divider = DIVIDER_TITLE_RE.exec(body)?.[1];
    const title = decodeEntities(stripTags(h1 || divider || ''));
    slides.push({
      index: slides.length,
      id: SLIDE_ID_RE.exec(attrs)?.[1] || ID_RE.exec(attrs)?.[1] || null,
      title,
      layout: slideLayoutFromAttrs(attrs),
    });
  }
  return slides;
}

export function clampSlideIndex(index: number, count: number): number {
  if (count <= 0) return 0;
  if (index < 0) return 0;
  if (index >= count) return count - 1;
  return index;
}

async function postSlideMutation(
  workspaceId: string,
  slug: string,
  action: 'insert' | 'delete' | 'duplicate' | 'reorder',
  body: Record<string, unknown>,
): Promise<SlideMutationResult> {
  const res = await authFetch(
    `/api/slides/projects/${encodeURIComponent(slug)}/slides/${action}`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ workspace_id: workspaceId, ...body }),
    },
  );
  const payload = (await res.json().catch(() => ({}))) as SlideMutationResult & {
    detail?: unknown;
  };
  if (!res.ok) {
    throw officeApiError(slidesApiErrorMessage(payload.detail, ''), msg('documents.office.page.changeFailed', { status: res.status }));
  }
  return payload;
}

export function deleteSlide(
  workspaceId: string,
  slug: string,
  index: number,
): Promise<SlideMutationResult> {
  return postSlideMutation(workspaceId, slug, 'delete', { index });
}

export function duplicateSlide(
  workspaceId: string,
  slug: string,
  index: number,
): Promise<SlideMutationResult> {
  return postSlideMutation(workspaceId, slug, 'duplicate', { index });
}

export function reorderSlides(
  workspaceId: string,
  slug: string,
  fromIndex: number,
  toIndex: number,
): Promise<SlideMutationResult> {
  return postSlideMutation(workspaceId, slug, 'reorder', {
    from_index: fromIndex,
    to_index: toIndex,
  });
}

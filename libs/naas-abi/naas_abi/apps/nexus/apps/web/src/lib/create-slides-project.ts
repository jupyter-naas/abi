import { authFetch } from '@/stores/auth';
import { dispatchSlidesDeckUpdated, useSlidesStore } from '@/stores/slides';
import { useWorkspaceStore } from '@/stores/workspace';
import { openFeatureAgentPane } from '@/lib/feature-agent-pane';
import {
  findSlidesPaneConversationId,
  slidesPaneConversationKey,
} from '@/lib/slides-pane-conversation';

export const DEFAULT_SLIDES_TITLE = 'Untitled presentation';

const REPO_ID_RE = /^[A-Za-z0-9._-]+\/[A-Za-z0-9._-]+$/;

/** FastAPI `detail` is a string, validation list, or `{msg}` object. */
export function parseFastApiDetail(detail: unknown): string {
  if (typeof detail === 'string') return detail.trim();
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (typeof item === 'string') return item.trim();
        if (item && typeof item === 'object' && 'msg' in item) {
          return String((item as { msg: unknown }).msg).trim();
        }
        return '';
      })
      .filter(Boolean)
      .join('; ');
  }
  if (detail && typeof detail === 'object') {
    const obj = detail as Record<string, unknown>;
    if (typeof obj.msg === 'string') return obj.msg.trim();
    if (typeof obj.message === 'string') return obj.message.trim();
    if ('detail' in obj) return parseFastApiDetail(obj.detail);
  }
  return '';
}

/** Human slides API error; never surface a raw owner/name as the cause. */
export function slidesApiErrorMessage(detail: unknown, fallback: string): string {
  const raw = parseFastApiDetail(detail);
  if (!raw) return fallback;
  if (REPO_ID_RE.test(raw)) {
    return (
      `Git repo '${raw}' is missing. Forgejo is not configured, ` +
      'or coding-init did not seed it.'
    );
  }
  return raw;
}

export function untitledSlidesSlug(now = Date.now()): string {
  return `untitled-${now.toString(36)}`;
}

export type CreatedSlidesProject = {
  slug: string;
  title: string;
};

/** Open the Slides pane beside the deck so the next message can edit it.
 *
 * Binds Nexus Slides when that agent is enabled in this workspace. Falls
 * back to the workspace default only when Slides is not on the roster.
 * A new deck always resets so a leftover picker choice cannot ride in.
 *
 * The composer model selection is left exactly as the user left it. The server
 * picks the model for a slides turn and reports it back on the stream's opening
 * `llm_model` frame, so the footer stays honest without the client guessing.
 */
export function openSlidesAgentPane(opts?: {
  freshChat?: boolean;
  slug?: string | null;
  title?: string | null;
}): void {
  const ws = useWorkspaceStore.getState();
  const slug = (opts?.slug ?? useSlidesStore.getState().selectedSlug ?? '').trim();
  const title = opts?.title ?? useSlidesStore.getState().selectedTitle;
  if (!opts?.freshChat && slug) {
    const workspaceId = ws.currentWorkspaceId || '';
    const boundId = workspaceId
      ? (ws.slidesPaneConversationByKey || {})[
          slidesPaneConversationKey(workspaceId, slug)
        ] ?? null
      : null;
    const found = findSlidesPaneConversationId({
      workspaceId,
      slug,
      conversations: ws.conversations,
      boundId,
      deckTitle: title,
    });
    ws.setPaneConversationId(found);
    if (found && workspaceId) {
      ws.rememberSlidesPaneConversation(workspaceId, slug, found);
    }
  }
  // An open deck always binds Slides. The workspace default has no
  // deck operation tools; keeping an explicit pick burns the step budget
  // on transfers.
  openFeatureAgentPane('slides', { freshChat: opts?.freshChat, resourceId: slug });
}

/** A slide after the cover of a new deck: a layout of the catalogue and its values. */
export type StarterSlide = { layout: string; slots: Record<string, unknown> };

/**
 * The editor's starter sequence after the cover (#2207): agenda, one section, one content slide,
 * closing, in the person's words. The agenda's entries are the write path's (the sections).
 */
export function starterSlides(words: {
  agenda: string;
  section: string;
  content: string;
  text: string;
  closing: string;
}): StarterSlide[] {
  return [
    { layout: 'agenda', slots: { title: words.agenda } },
    { layout: 'section', slots: { title: words.section } },
    { layout: 'one-column', slots: { title: words.content, body: words.text } },
    { layout: 'closing', slots: { title: words.closing } },
  ];
}

/** A new deck. Without a template id the server starts it on its default template
 * (`slides_default_template_id`). `slides` follow its cover; a template whose layouts do not
 * take them gets the cover alone. */
export async function createUntitledSlidesProject(
  workspaceId: string,
  templateId?: string,
  slides: StarterSlide[] = [],
): Promise<CreatedSlidesProject> {
  let lastError = 'Failed to create presentation';
  let starter = slides;
  for (let attempt = 0; attempt < 4; attempt += 1) {
    const slug = untitledSlidesSlug(Date.now() + attempt);
    const res = await authFetch('/api/slides/projects', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        workspace_id: workspaceId,
        title: DEFAULT_SLIDES_TITLE,
        slug,
        ...(templateId ? { template_id: templateId } : {}),
        ...(starter.length ? { slides: starter } : {}),
      }),
    });
    if (res.ok) {
      const created = (await res.json()) as { slug: string; title?: string };
      return {
        slug: created.slug,
        title: created.title || DEFAULT_SLIDES_TITLE,
      };
    }
    const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
    lastError = slidesApiErrorMessage(body.detail, `Failed (${res.status})`);
    // The template's layouts refuse the starter: the cover alone.
    if (res.status === 422 && starter.length) starter = [];
    if (res.status !== 409 && res.status !== 422) {
      throw new Error(lastError);
    }
  }
  throw new Error(lastError);
}

/** Open the Slides feature on a deck (Forgejo HTML preview).

 * Used for intentional UI actions (New presentation, apply template). Chat
 * publish results (create_deck and other deck-shaped tool outputs)
 * do not call this: they render a presentation card and the user clicks to open.
 * No-ops navigation when already on that deck route.
 */
export function jumpToSlidesDeck(opts: {
  workspaceId: string;
  slug: string;
  title?: string | null;
  navigate: (href: string) => void;
  pathname?: string | null;
}): void {
  const workspaceId = (opts.workspaceId || '').trim();
  const slug = (opts.slug || '').trim();
  if (!workspaceId || !slug) return;

  const title = (opts.title || '').trim() || null;
  useSlidesStore.getState().setSelectedSlug(slug);
  if (title) useSlidesStore.getState().setSelectedTitle(title);
  openSlidesAgentPane({ slug, title });

  const target = `/workspace/${encodeURIComponent(workspaceId)}/slides/${encodeURIComponent(slug)}`;
  const path = opts.pathname ?? (typeof window !== 'undefined' ? window.location.pathname : '');
  const alreadyThere =
    typeof path === 'string' &&
    (path === target || path.endsWith(`/slides/${slug}`) || path.includes(`/slides/${slug}/`));
  if (!alreadyThere) {
    opts.navigate(target);
  }
}

/** One click: a deck on a template (the server's default without one), open the
 * deck, open the pane. */
export async function startNewPresentation(
  workspaceId: string,
  navigate: (href: string) => void,
  templateId?: string,
  slides: StarterSlide[] = [],
): Promise<CreatedSlidesProject> {
  const created = await createUntitledSlidesProject(workspaceId, templateId, slides);
  jumpToSlidesDeck({
    workspaceId,
    slug: created.slug,
    title: created.title,
    navigate,
  });
  return created;
}

/** Put the open deck on a template, or create a new presentation from it. */
export async function applySlidesTemplate(
  workspaceId: string,
  templateId: string,
  openSlug: string | null,
  navigate: (href: string) => void,
): Promise<CreatedSlidesProject> {
  if (!openSlug) {
    return startNewPresentation(workspaceId, navigate, templateId);
  }
  const res = await authFetch(
    `/api/slides/projects/${encodeURIComponent(openSlug)}/apply-template`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ workspace_id: workspaceId, template_id: templateId }),
    },
  );
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
    throw new Error(slidesApiErrorMessage(body.detail, `Failed (${res.status})`));
  }
  const title = useSlidesStore.getState().selectedTitle || DEFAULT_SLIDES_TITLE;
  dispatchSlidesDeckUpdated({ slug: openSlug, source: 'template' });
  useSlidesStore.getState().requestDeckRefresh(openSlug);
  openSlidesAgentPane();
  return { slug: openSlug, title };
}

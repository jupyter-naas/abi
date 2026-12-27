'use client';

/**
 * The preview a gallery card or a template opens, in the page (as Apps' `?open=`): every part
 * of the item (slides, sheet tabs, sections) rendered from its own HTML, the way the covers are,
 * or a template's parts as its cover cards (the API serves a template's outline, not its HTML).
 * The page keeps what is open in `?open=<slug>` or `?open=template:<id>`.
 */
import { useEffect, useMemo, useState } from 'react';
import { ExternalLink, Loader2, Plus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, useText, UserError, type Text } from '@/i18n/message';
import { SettingsBackButton } from '@/components/settings/settings-ui';
import { Button } from '@/components/ui/button';
import { PageHeader } from '@/components/ui/page-header';
import { authFetch } from '@/stores/auth';
import { resolveOfficePreviewAssets } from './office-assets';
import { OfficeCoverFallback, OfficePartThumb, type OfficeCoverFit } from './office-cover-thumb';
import type { OfficeGalleryProject, OfficeGalleryTemplate } from './office-index-gallery';
import type { OfficeKind } from './office-kinds';
import { OFFICE_TEMPLATE_CATALOGS } from './office-templates';

const TEMPLATE_PREFIX = 'template:';
/** More parts than any real item holds: the count stops there. */
const MAX_PARTS = 200;

export type OfficeOpenTarget = { type: 'item'; slug: string } | { type: 'template'; id: string };

/** `?open=` → what it opens; null when nothing is. */
export function parseOfficeOpen(value: string | null | undefined): OfficeOpenTarget | null {
  if (!value) return null;
  if (value.startsWith(TEMPLATE_PREFIX)) {
    const id = value.slice(TEMPLATE_PREFIX.length);
    return id ? { type: 'template', id } : null;
  }
  return { type: 'item', slug: value };
}

export function officeOpenValue(target: OfficeOpenTarget): string {
  return target.type === 'template' ? `${TEMPLATE_PREFIX}${target.id}` : target.slug;
}

/** How many parts `prepare` can cut out of the HTML (slides, tabs, sections). */
export function countOfficeParts(html: string, prepare: OfficeCoverFit['prepareCoverHtml']): number {
  let count = 0;
  while (count < MAX_PARTS && prepare(html, count)) count += 1;
  return count;
}

async function fetchItemHtml(kind: OfficeKind, workspaceId: string, slug: string): Promise<string> {
  const res = await authFetch(
    `/api/${kind.id}/projects/${encodeURIComponent(slug)}/${kind.noun}?workspace_id=${encodeURIComponent(workspaceId)}`,
  );
  if (!res.ok) throw new UserError(msg('documents.office.preview.loadFailed', { noun: kind.noun, status: res.status }));
  const type = (res.headers.get('content-type') || '').toLowerCase();
  const html = type.includes('application/json')
    ? ((await res.json()) as { html?: unknown }).html
    : await res.text();
  if (typeof html !== 'string' || !html) throw new UserError(msg('documents.office.preview.empty', { noun: kind.noun }));
  return resolveOfficePreviewAssets(kind.id, html, workspaceId, slug);
}

function PartFrame({ kind, index, children }: { kind: OfficeKind; index: number; children: React.ReactNode }) {
  return (
    <figure className="m-0" data-testid={`${kind.testIdPrefix}-preview-part`}>
      <div className={`relative ${kind.aspectClass} w-full overflow-hidden border border-border bg-background shadow-sm`}>
        {children}
      </div>
      <figcaption className="mt-1 text-xs text-muted-foreground">{index + 1}</figcaption>
    </figure>
  );
}

function ItemParts({ kind, fit, workspaceId, slug, title }: { kind: OfficeKind; fit: OfficeCoverFit; workspaceId: string; slug: string; title: string }) {
  const t = useTranslations('documents.office.preview');
  const text = useText();
  const [state, setState] = useState<{ html: string | null; error: Text | null }>({ html: null, error: null });

  useEffect(() => {
    let cancelled = false;
    setState({ html: null, error: null });
    fetchItemHtml(kind, workspaceId, slug)
      .then((html) => !cancelled && setState({ html, error: null }))
      .catch((e: Error) => !cancelled && setState({ html: null, error: e instanceof UserError ? e.text : e.message }));
    return () => {
      cancelled = true;
    };
  }, [kind, workspaceId, slug]);

  const count = useMemo(() => (state.html ? countOfficeParts(state.html, fit.prepareCoverHtml) : 0), [state.html, fit]);

  if (state.error) return <p className="py-12 text-center text-sm text-red-600">{text(state.error)}</p>;
  if (!state.html) {
    return (
      <div className="flex items-center justify-center py-20 text-sm text-muted-foreground">
        <Loader2 size={16} className="me-2 animate-spin" />
        {t('loading')}
      </div>
    );
  }
  if (count === 0) return <p className="py-12 text-center text-sm text-muted-foreground">{t('nothing')}</p>;
  return (
    <>
      {Array.from({ length: count }, (_, index) => (
        <PartFrame key={index} kind={kind} index={index}>
          <OfficePartThumb
            fit={fit}
            testId={`${kind.testIdPrefix}-preview-frame`}
            html={state.html as string}
            index={index}
            title={t('partTitle', { title, index: index + 1 })}
          />
        </PartFrame>
      ))}
    </>
  );
}

function TemplateParts({ kind, template, templates }: { kind: OfficeKind; template: OfficeGalleryTemplate; templates: OfficeGalleryTemplate[] }) {
  const text = useText();
  const catalog = OFFICE_TEMPLATE_CATALOGS[kind.id];
  const preview = catalog.previewColors(template.id, templates);
  const parts = template[kind.templateParts] ?? [];
  if (parts.length === 0) {
    return (
      <PartFrame kind={kind} index={0}>
        <OfficeCoverFallback kind={kind} title={template.name} preview={preview} />
      </PartFrame>
    );
  }
  return (
    <>
      {parts.map((part, index) => (
        <PartFrame key={index} kind={kind} index={index}>
          <OfficeCoverFallback kind={kind} title={text(catalog.partLabel(part))} preview={preview} />
        </PartFrame>
      ))}
    </>
  );
}

export function OfficePreview({
  kind,
  fit,
  workspaceId,
  target,
  projects,
  templates,
  backLabel,
  creating = false,
  onBack,
  onOpenItem,
  onUseTemplate,
}: {
  kind: OfficeKind;
  fit: OfficeCoverFit;
  workspaceId: string;
  target: OfficeOpenTarget;
  projects: OfficeGalleryProject[];
  templates: OfficeGalleryTemplate[];
  /** The page's name, on the way back ("Slides"). */
  backLabel: string;
  creating?: boolean;
  onBack: () => void;
  onOpenItem: (slug: string, title: string) => void;
  onUseTemplate: (templateId: string) => void;
}) {
  const project = target.type === 'item' ? projects.find((p) => p.slug === target.slug) : undefined;
  const template = target.type === 'template' ? templates.find((t) => t.id === target.id) : undefined;
  const title = project?.title ?? template?.name ?? (target.type === 'item' ? target.slug : target.id);
  const parts = template?.[kind.templateParts]?.length;
  const t = useTranslations('documents.office.preview');

  return (
    <div className="space-y-4" data-testid={`${kind.testIdPrefix}-preview`}>
      <PageHeader
        leading={<SettingsBackButton label={backLabel} onClick={onBack} />}
        title={title}
        description={
          target.type === 'template'
            ? template?.description || t('templateDescription', { noun: kind.noun })
            : t('itemDescription', { noun: kind.noun })
        }
        badge={target.type === 'template' ? (parts ? t('parts', { count: parts }) : t('template')) : undefined}
        actions={
          target.type === 'template' ? (
            <Button size="sm" disabled={creating || !template} onClick={() => onUseTemplate(target.id)}>
              <Plus size={14} aria-hidden="true" />
              {t('useTemplate')}
            </Button>
          ) : (
            <Button size="sm" onClick={() => onOpenItem(target.slug, title)}>
              <ExternalLink size={14} aria-hidden="true" />
              {t('openEditor')}
            </Button>
          )
        }
      />
      <div className="mx-auto grid max-w-5xl gap-6">
        {target.type === 'item' ? (
          <ItemParts kind={kind} fit={fit} workspaceId={workspaceId} slug={target.slug} title={title} />
        ) : template ? (
          <TemplateParts kind={kind} template={template} templates={templates} />
        ) : (
          <p className="py-12 text-center text-sm text-muted-foreground">{t('templateMissing')}</p>
        )}
      </div>
    </div>
  );
}

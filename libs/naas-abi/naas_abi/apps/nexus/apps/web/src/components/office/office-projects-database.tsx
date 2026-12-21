'use client';

/**
 * A workspace's documents, workbooks or decks as a database (the Datasets pattern,
 * `components/database-view`): gallery, table and list views, a search, filters, a sort and
 * the properties shown, saved per workspace. The gallery cards keep the project's cover
 * (`OfficeIndexCard`); archived projects are one more view, not a separate page.
 */
import { useMemo, useState } from 'react';
import { useTranslations } from 'next-intl';
import { LayoutGrid, LayoutTemplate, List, Table2 } from 'lucide-react';
import { useText } from '@/i18n/message';
import { Badge } from '@/components/ui/badge';
import { createSchema, type PropertyDef, type ViewConfig } from '@/components/database-view/model';
import { useDatabaseViews, type DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import type { OfficeCoverFit } from './office-cover-thumb';
import {
  OfficeIndexCard,
  OfficeTemplateCards,
  type OfficeGalleryProject,
  type OfficeGalleryTemplate,
} from './office-index-gallery';
import type { OfficeKind, OfficeKindId } from './office-kinds';
import { OFFICE_TEMPLATE_CATALOGS } from './office-templates';

/** The fields of a project the database reads. */
export type OfficeDatabaseProject = OfficeGalleryProject & {
  updated_at?: string | null;
  archived?: boolean;
};

/** A project's status: an id; its words are the schema's (`OfficeDatabaseLabels`). */
export const OFFICE_STATUS = { active: 'active', archived: 'archived' } as const;
export type OfficeStatus = (typeof OFFICE_STATUS)[keyof typeof OFFICE_STATUS];

export interface OfficeProjectRecord<P extends OfficeDatabaseProject = OfficeDatabaseProject> {
  project: P;
  slug: string;
  title: string;
  /** The seed template's name, null when unknown. */
  template: string | null;
  status: OfficeStatus;
  /** The last change (ISO), null when unknown. */
  updatedAt: string | null;
}

export type OfficeProjectKey = 'title' | 'template' | 'status' | 'updated';
export type OfficeProjectViewType = 'gallery' | 'table' | 'list';

/** The database's words in the page's language (`useOfficeDatabaseLabels`). */
export interface OfficeDatabaseLabels {
  properties: Record<OfficeProjectKey, string>;
  status: Record<OfficeStatus, string>;
  views: Record<OfficeProjectViewType | 'archived', string>;
}

export function officeProjectRecords<P extends OfficeDatabaseProject>(
  projects: P[],
  templates: Pick<OfficeGalleryTemplate, 'id' | 'name'>[],
): OfficeProjectRecord<P>[] {
  const names = new Map(templates.map((t) => [t.id, t.name]));
  return projects.map((project) => ({
    project,
    slug: project.slug,
    title: project.title,
    template: names.get(project.template_id) ?? (project.template_id || null),
    status: project.archived ? OFFICE_STATUS.archived : OFFICE_STATUS.active,
    updatedAt: project.updated_at ?? null,
  }));
}

const one = (value: string | null | undefined): string[] => (value ? [value] : []);

export type OfficeProjectsSchema = ReturnType<typeof officeProjectsSchema>;

/** The columns, in the language of `labels`: the status reads as its words, so filters match them. */
export function officeProjectsSchema(labels: OfficeDatabaseLabels) {
  const properties: PropertyDef<OfficeProjectRecord, OfficeProjectKey>[] = [
    { key: 'title', label: labels.properties.title, type: 'title', values: (r) => [r.title] },
    { key: 'template', label: labels.properties.template, type: 'select', values: (r) => one(r.template) },
    {
      key: 'status',
      label: labels.properties.status,
      type: 'select',
      values: (r) => [labels.status[r.status]],
      options: [labels.status.active, labels.status.archived],
    },
    {
      key: 'updated',
      label: labels.properties.updated,
      type: 'date',
      values: (r) => one(r.updatedAt?.slice(0, 10)),
      sortValue: (r) => r.updatedAt ?? '',
    },
  ];
  return createSchema<OfficeProjectRecord, OfficeProjectKey>(properties);
}

const PROPERTY_KEYS: OfficeProjectKey[] = ['title', 'template', 'status', 'updated'];

const DEFAULT_VISIBLE: Record<OfficeProjectViewType, OfficeProjectKey[]> = {
  gallery: ['updated'],
  table: ['template', 'status', 'updated'],
  list: ['template', 'updated'],
};

const VIEW_ICONS = { gallery: LayoutGrid, table: Table2, list: List } as const;
const VIEW_TYPE_IDS: OfficeProjectViewType[] = ['gallery', 'table', 'list'];

/** The English status words saved by views made before the catalog (#2150). */
const ENGLISH_STATUS: Record<string, OfficeStatus> = { active: 'active', archived: 'archived' };

/**
 * The views of a kind: Gallery and Table of the active projects, then the archived ones, named
 * and filtered in the language of `labels`. Version 2 rewrites the English status filters views
 * saved before (`Active`, `Archived`) into the page's words.
 */
export function officeProjectViews(
  kindId: OfficeKindId,
  labels: OfficeDatabaseLabels,
): DatabaseViewsOptions<OfficeProjectKey, OfficeProjectViewType> {
  const viewTypeLabels: Record<OfficeProjectViewType, string> = {
    gallery: labels.views.gallery,
    table: labels.views.table,
    list: labels.views.list,
  };
  const options: DatabaseViewsOptions<OfficeProjectKey, OfficeProjectViewType> = {
    storagePrefix: `nexus.${kindId}.projects.views.v1`,
    version: 2,
    upgrade: (views) =>
      views.map((view) => ({
        ...view,
        filters: view.filters.map((filter) => {
          const status = filter.property === 'status' ? ENGLISH_STATUS[filter.value.trim().toLowerCase()] : undefined;
          return status ? { ...filter, value: labels.status[status] } : filter;
        }),
      })),
    viewTypeLabels,
    propertyKeys: PROPERTY_KEYS,
    titleKey: 'title',
    createView: (type, name) => ({ name, type, visible: [...DEFAULT_VISIBLE[type]], filters: [], sort: null, groupBy: null }),
    defaultViews: () => {
      const status = (value: OfficeStatus, view: Omit<ViewConfig<OfficeProjectKey, OfficeProjectViewType>, 'id'>) => ({
        ...view,
        filters: [{ id: `status-${value}`, property: 'status' as const, operator: 'is' as const, value: labels.status[value] }],
        sort: { property: 'updated' as const, direction: 'desc' as const },
      });
      return [
        status(OFFICE_STATUS.active, options.createView('gallery', labels.views.gallery)),
        status(OFFICE_STATUS.active, options.createView('table', labels.views.table)),
        status(OFFICE_STATUS.archived, options.createView('gallery', labels.views.archived)),
      ];
    },
  };
  return options;
}

/** The database's words in the page's language, stable while it does not change. */
export function useOfficeDatabaseLabels(): OfficeDatabaseLabels {
  const t = useTranslations('documents.office.database');
  return useMemo(
    () => ({
      properties: {
        title: t('properties.title'),
        template: t('properties.template'),
        status: t('properties.status'),
        updated: t('properties.updated'),
      },
      status: { active: t('status.active'), archived: t('status.archived') },
      views: { gallery: t('views.gallery'), table: t('views.table'), list: t('views.list'), archived: t('views.archived') },
    }),
    [t],
  );
}

/** Blank has nothing to preview: it starts at once. */
function isBlankCard(kind: OfficeKind, templates: OfficeGalleryTemplate[], templateId: string): boolean {
  return OFFICE_TEMPLATE_CATALOGS[kind.id].homeCards(templates).some((card) => card.id === templateId && card.blank);
}

/** The rows a view shows: its filters, the search, its sort, then its grouping. */
export function officeProjectGroups(
  schema: OfficeProjectsSchema,
  records: OfficeProjectRecord[],
  view: ViewConfig<OfficeProjectKey, OfficeProjectViewType>,
  search: string,
) {
  const { applyFilters, applySearch, applySort, groupRecords } = schema;
  return groupRecords(applySort(applySearch(applyFilters(records, view.filters, view.columnFilters), search), view.sort), view.groupBy);
}

function PropertyText({
  schema,
  record,
  propertyKey,
}: {
  schema: OfficeProjectsSchema;
  record: OfficeProjectRecord;
  propertyKey: OfficeProjectKey;
}) {
  const text = schema.propertyText(record, propertyKey);
  return <span className={text ? undefined : 'text-muted-foreground'}>{text || '—'}</span>;
}

export function OfficeProjectsDatabase<P extends OfficeDatabaseProject>({
  kind,
  fit,
  workspaceId,
  projects,
  templates,
  onOpen,
  onRename,
  onArchive,
  onCreate,
  onPreviewTemplate,
  creating = false,
}: {
  kind: OfficeKind;
  fit: OfficeCoverFit;
  workspaceId: string;
  /** Active and archived ones: the views tell them apart. */
  projects: P[];
  templates: OfficeGalleryTemplate[];
  onOpen: (project: P) => void;
  onRename?: (project: P, title: string) => void;
  /** Archives an active project, restores an archived one. */
  onArchive?: (project: P) => void;
  /** Given, a Templates tab (after Gallery) lists them all; a click previews one (`onPreviewTemplate`),
   *  Blank starts at once (`onCreate`). */
  onCreate?: (templateId: string) => void;
  onPreviewTemplate?: (templateId: string) => void;
  creating?: boolean;
}) {
  const t = useTranslations('documents.office.database');
  const tk = useTranslations('documents.office.kinds');
  const text = useText();
  const labels = useOfficeDatabaseLabels();
  const schema = useMemo(() => officeProjectsSchema(labels), [labels]);
  const viewTypes = useMemo<ViewTypeDef<OfficeProjectViewType>[]>(
    () => VIEW_TYPE_IDS.map((type) => ({ type, label: labels.views[type], icon: VIEW_ICONS[type] })),
    [labels],
  );
  const viewsOptions = useMemo(() => officeProjectViews(kind.id, labels), [kind.id, labels]);
  const api = useDatabaseViews(workspaceId || null, viewsOptions);
  const [search, setSearch] = useState('');
  // The Templates tab: not a saved view, the page's own (it shows no projects).
  const [showTemplates, setShowTemplates] = useState(false);
  const templatesTab = onCreate
    ? {
        id: 'templates',
        label: t('templatesTab'),
        icon: LayoutTemplate,
        active: showTemplates,
        onSelect: () => setShowTemplates(true),
        onLeave: () => setShowTemplates(false),
      }
    : undefined;
  const records = useMemo(() => officeProjectRecords(projects, templates), [projects, templates]);
  const view = api.activeView;
  const shown = useMemo(() => officeProjectGroups(schema, records, view, search), [schema, records, view, search]);
  const count = shown.reduce((n, group) => n + group.records.length, 0);
  const templateCount = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return OFFICE_TEMPLATE_CATALOGS[kind.id]
      .homeCards(templates)
      .filter((card) => !needle || text(card.label).toLowerCase().includes(needle)).length;
  }, [kind.id, templates, search, text]);
  const onTemplates = showTemplates && !!onCreate;
  const noun = kind.noun;
  const projectOf = (record: OfficeProjectRecord) => record.project as P;

  return (
    <div className="flex flex-col gap-3" data-testid={`${kind.id}-projects-db`}>
      <ViewBar
        api={api}
        schema={schema}
        viewTypes={viewTypes}
        records={records}
        search={search}
        onSearchChange={setSearch}
        count={onTemplates ? templateCount : count}
        countLabel={(n) => (onTemplates ? t('templateCount', { count: n }) : t('itemCount', { noun, count: n }))}
        defaultFilterProperty="template"
        groupedTypes={[]}
        defaultGroupBy="template"
        iconOnly
        singleRow
        flush
        pinnedTab={templatesTab}
      />
      {onTemplates ? (
        <OfficeTemplateCards
          kind={kind}
          templates={templates}
          creating={creating}
          search={search}
          onSelect={(templateId) =>
            onPreviewTemplate && !isBlankCard(kind, templates, templateId) ? onPreviewTemplate(templateId) : onCreate(templateId)
          }
          className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4"
        />
      ) : api.hydrated || !workspaceId ? (
        count === 0 ? (
          <p className="py-12 text-center text-sm text-muted-foreground" data-testid={`${kind.id}-projects-db-empty`}>
            {records.length === 0 ? tk(`${kind.id}.empty`) : t('noMatch', { noun })}
          </p>
        ) : (
          <DatabaseBody
            schema={schema}
            view={view}
            groups={shown}
            facetRecords={records}
            onViewChange={api.updateActiveView}
            getId={(record) => record.slug}
            onOpen={(record) => onOpen(projectOf(record))}
            renderCard={(record, visible) => {
              const project = projectOf(record);
              const badges = visible
                .map((key) => {
                  const value = schema.propertyText(record, key);
                  return value ? (
                    <Badge key={key} title={schema.propertyByKey[key].label}>
                      {value}
                    </Badge>
                  ) : null;
                })
                .filter(Boolean);
              return (
                <OfficeIndexCard
                  kind={kind}
                  fit={fit}
                  project={project}
                  workspaceId={workspaceId}
                  templates={templates}
                  archived={!!project.archived}
                  opensPreview
                  onOpen={() => onOpen(project)}
                  onRename={onRename ? (title) => onRename(project, title) : undefined}
                  onArchive={onArchive ? () => onArchive(project) : undefined}
                >
                  {badges.length > 0 ? <div className="flex flex-wrap gap-1">{badges}</div> : null}
                </OfficeIndexCard>
              );
            }}
            renderValue={(record, key) => <PropertyText schema={schema} record={record} propertyKey={key} />}
          />
        )
      ) : null}
    </div>
  );
}

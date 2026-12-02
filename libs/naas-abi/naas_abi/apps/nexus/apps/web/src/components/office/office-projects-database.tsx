'use client';

/**
 * A workspace's documents, workbooks or decks as a database (the Datasets pattern,
 * `components/database-view`): gallery, table and list views, a search, filters, a sort and
 * the properties shown, saved per workspace. The gallery cards keep the project's cover
 * (`OfficeIndexCard`); archived projects are one more view, not a separate page.
 */
import { useMemo, useState } from 'react';
import { LayoutGrid, LayoutTemplate, List, Table2 } from 'lucide-react';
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

export const OFFICE_STATUS = { active: 'Active', archived: 'Archived' } as const;

export interface OfficeProjectRecord<P extends OfficeDatabaseProject = OfficeDatabaseProject> {
  project: P;
  slug: string;
  title: string;
  /** The seed template's name, null when unknown. */
  template: string | null;
  status: (typeof OFFICE_STATUS)[keyof typeof OFFICE_STATUS];
  /** The last change (ISO), null when unknown. */
  updatedAt: string | null;
}

export type OfficeProjectKey = 'title' | 'template' | 'status' | 'updated';
export type OfficeProjectViewType = 'gallery' | 'table' | 'list';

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

const PROPERTIES: PropertyDef<OfficeProjectRecord, OfficeProjectKey>[] = [
  { key: 'title', label: 'Title', type: 'title', values: (r) => [r.title] },
  { key: 'template', label: 'Template', type: 'select', values: (r) => one(r.template) },
  {
    key: 'status',
    label: 'Status',
    type: 'select',
    values: (r) => [r.status],
    options: [OFFICE_STATUS.active, OFFICE_STATUS.archived],
  },
  {
    key: 'updated',
    label: 'Updated',
    type: 'date',
    values: (r) => one(r.updatedAt?.slice(0, 10)),
    sortValue: (r) => r.updatedAt ?? '',
  },
];

export const OFFICE_PROJECTS_SCHEMA = createSchema<OfficeProjectRecord, OfficeProjectKey>(PROPERTIES);

const VIEW_TYPE_LABELS: Record<OfficeProjectViewType, string> = { gallery: 'Gallery', table: 'Table', list: 'List' };

const DEFAULT_VISIBLE: Record<OfficeProjectViewType, OfficeProjectKey[]> = {
  gallery: ['updated'],
  table: ['template', 'status', 'updated'],
  list: ['template', 'updated'],
};

const VIEW_TYPES: ViewTypeDef<OfficeProjectViewType>[] = [
  { type: 'gallery', label: VIEW_TYPE_LABELS.gallery, icon: LayoutGrid },
  { type: 'table', label: VIEW_TYPE_LABELS.table, icon: Table2 },
  { type: 'list', label: VIEW_TYPE_LABELS.list, icon: List },
];

/** The views of a kind: Gallery and Table of the active projects, then the archived ones. */
export function officeProjectViews(kindId: OfficeKindId): DatabaseViewsOptions<OfficeProjectKey, OfficeProjectViewType> {
  const options: DatabaseViewsOptions<OfficeProjectKey, OfficeProjectViewType> = {
    storagePrefix: `nexus.${kindId}.projects.views.v1`,
    viewTypeLabels: VIEW_TYPE_LABELS,
    propertyKeys: PROPERTIES.map((p) => p.key),
    titleKey: 'title',
    createView: (type, name) => ({ name, type, visible: [...DEFAULT_VISIBLE[type]], filters: [], sort: null, groupBy: null }),
    defaultViews: () => {
      const status = (value: string, view: Omit<ViewConfig<OfficeProjectKey, OfficeProjectViewType>, 'id'>) => ({
        ...view,
        filters: [{ id: `status-${value.toLowerCase()}`, property: 'status' as const, operator: 'is' as const, value }],
        sort: { property: 'updated' as const, direction: 'desc' as const },
      });
      return [
        status(OFFICE_STATUS.active, options.createView('gallery', 'Gallery')),
        status(OFFICE_STATUS.active, options.createView('table', 'Table')),
        status(OFFICE_STATUS.archived, options.createView('gallery', 'Archived')),
      ];
    },
  };
  return options;
}

/** Blank has nothing to preview: it starts at once. */
function isBlankCard(kind: OfficeKind, templates: OfficeGalleryTemplate[], templateId: string): boolean {
  return OFFICE_TEMPLATE_CATALOGS[kind.id].homeCards(templates).some((card) => card.id === templateId && card.blank);
}

/** The rows a view shows: its filters, the search, its sort, then its grouping. */
export function officeProjectGroups(
  records: OfficeProjectRecord[],
  view: ViewConfig<OfficeProjectKey, OfficeProjectViewType>,
  search: string,
) {
  const { applyFilters, applySearch, applySort, groupRecords } = OFFICE_PROJECTS_SCHEMA;
  return groupRecords(applySort(applySearch(applyFilters(records, view.filters, view.columnFilters), search), view.sort), view.groupBy);
}

function PropertyText({ record, propertyKey }: { record: OfficeProjectRecord; propertyKey: OfficeProjectKey }) {
  const text = OFFICE_PROJECTS_SCHEMA.propertyText(record, propertyKey);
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
  const viewsOptions = useMemo(() => officeProjectViews(kind.id), [kind.id]);
  const api = useDatabaseViews(workspaceId || null, viewsOptions);
  const [search, setSearch] = useState('');
  // The Templates tab: not a saved view, the page's own (it shows no projects).
  const [showTemplates, setShowTemplates] = useState(false);
  const templatesTab = onCreate
    ? {
        id: 'templates',
        label: 'Templates',
        icon: LayoutTemplate,
        active: showTemplates,
        onSelect: () => setShowTemplates(true),
        onLeave: () => setShowTemplates(false),
      }
    : undefined;
  const records = useMemo(() => officeProjectRecords(projects, templates), [projects, templates]);
  const view = api.activeView;
  const shown = useMemo(() => officeProjectGroups(records, view, search), [records, view, search]);
  const count = shown.reduce((n, group) => n + group.records.length, 0);
  const templateCount = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return OFFICE_TEMPLATE_CATALOGS[kind.id]
      .homeCards(templates)
      .filter((card) => !needle || card.label.toLowerCase().includes(needle)).length;
  }, [kind.id, templates, search]);
  const onTemplates = showTemplates && !!onCreate;
  const noun = kind.noun;
  const projectOf = (record: OfficeProjectRecord) => record.project as P;

  return (
    <div className="flex flex-col gap-3" data-testid={`${kind.id}-projects-db`}>
      <ViewBar
        api={api}
        schema={OFFICE_PROJECTS_SCHEMA}
        viewTypes={VIEW_TYPES}
        records={records}
        search={search}
        onSearchChange={setSearch}
        count={onTemplates ? templateCount : count}
        countLabel={(n) =>
          onTemplates ? `${n} ${n === 1 ? 'template' : 'templates'}` : `${n} ${n === 1 ? noun : `${noun}s`}`
        }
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
            {records.length === 0 ? kind.emptyLabel : `No ${noun} matches this view. Change the search or the filters.`}
          </p>
        ) : (
          <DatabaseBody
            schema={OFFICE_PROJECTS_SCHEMA}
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
                  const text = OFFICE_PROJECTS_SCHEMA.propertyText(record, key);
                  return text ? (
                    <Badge key={key} title={OFFICE_PROJECTS_SCHEMA.propertyByKey[key].label}>
                      {text}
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
            renderValue={(record, key) => <PropertyText record={record} propertyKey={key} />}
          />
        )
      ) : null}
    </div>
  );
}

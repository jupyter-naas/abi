'use client';

/**
 * One ontology's Details tab: its read-only fields (the page heading above the tabs
 * names it and holds Save).
 */
import { useFormatter, useTranslations } from 'next-intl';
import { Card } from '@/components/ui/card';
import { dashboardOntologies, type DashboardTile, type OntologyDeclaration } from '@/lib/ontology-dashboard';
import { isCreatedOntology } from '@/lib/ontology-create';
import type { OntologyFileMeta, OntologyRecord } from '@/lib/ontology-page';
import { cn } from '@/lib/utils';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import '@/app/account/profile/profile.css';
import '@/components/access/policies/policies.css';
import '@/components/shell/sidebar/ontology-dictionary-entry.css';

function readOnlyText(id: string, label: string, value: string, empty: string, multiline = false) {
  const shared = {
    id,
    value,
    readOnly: true,
    'aria-readonly': true as const,
    placeholder: empty,
    className: 'account-profile-field-input account-profile-field-input-readonly',
  };
  return (
    <div className={cn('account-profile-field', multiline && 'access-policy-description-field')}>
      <label className="account-profile-field-label" htmlFor={id}>{label}</label>
      {multiline
        ? <textarea {...shared} rows={3} className={cn(shared.className, 'ontology-term-field-area')} />
        : <input type="text" {...shared} />}
    </div>
  );
}

export function OntologyDetails({
  tile,
  record,
  meta,
  ontologies,
}: {
  tile: DashboardTile;
  record: OntologyRecord | undefined;
  meta: OntologyFileMeta | undefined;
  ontologies: OntologyDeclaration[];
}) {
  const t = useTranslations('ontology.details');
  const tModel = useTranslations('ontology.model');
  const tc = useTranslations('common');
  const format = useFormatter();
  const empty = tc('notSpecified');
  const declaration = dashboardOntologies(ontologies, [tile.path])[0];
  const iri = declaration?.id || meta?.iri || '';
  const file = isCreatedOntology(meta)
    ? t('namedGraphFile', { name: tile.path.split('/').pop() || tile.path })
    : tile.path.split('/').pop() || tile.path;
  return (
    <article className="min-w-0 flex-1" aria-label={tile.name}>
      <div className="access-policy-page access-instance-page ontology-term-page" data-ontology-details={tile.path}>
        <section className="access-policy-editor access-policy-editor-sections" aria-label={t('section', { name: tile.name })}>
          <Card>
            <div className="account-profile-form-grid">
              {readOnlyText('ontology-iri', t('iri'), iri, empty)}
              {readOnlyText('ontology-description', tc('description'), tile.description || '', empty, true)}
              {readOnlyText('ontology-file', tc('file'), file, empty)}
              {readOnlyText('ontology-module', tc('module'), tile.moduleName, empty)}
              {readOnlyText('ontology-source', tc('source'), tModel('source', { source: record?.source || 'module' }), empty)}
              {readOnlyText('ontology-imports', t('imports'), (meta?.imports || []).join('\n'), empty, true)}
              {readOnlyText('ontology-license', tc('license'), meta?.license || '', empty)}
              {readOnlyText('ontology-contributors', t('contributors'), format.list(meta?.contributors || []), empty)}
              {readOnlyText('ontology-date', tc('date'), meta?.date || '', empty)}
              {readOnlyText('ontology-modified-by', t('lastModifiedBy'), '', empty)}
              {readOnlyText('ontology-modified-at', t('lastModifiedAt'), '', empty)}
            </div>
          </Card>
        </section>
      </div>
    </article>
  );
}

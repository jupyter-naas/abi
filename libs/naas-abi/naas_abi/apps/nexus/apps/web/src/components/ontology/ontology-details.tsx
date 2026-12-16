'use client';

/**
 * One ontology's Details tab: its read-only fields (the page heading above the tabs
 * names it and holds Save).
 */
import { Card } from '@/components/ui/card';
import { dashboardOntologies, type DashboardTile, type OntologyDeclaration } from '@/lib/ontology-dashboard';
import { isCreatedOntology } from '@/lib/ontology-create';
import type { OntologyFileMeta, OntologyRecord } from '@/lib/ontology-page';
import { cn } from '@/lib/utils';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import '@/app/account/profile/profile.css';
import '@/components/access/policies/policies.css';
import '@/components/shell/sidebar/ontology-dictionary-entry.css';

function readOnlyText(id: string, label: string, value: string, multiline = false) {
  const shared = {
    id,
    value,
    readOnly: true,
    'aria-readonly': true as const,
    placeholder: 'Not specified',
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
  const declaration = dashboardOntologies(ontologies, [tile.path])[0];
  const iri = declaration?.id || meta?.iri || '';
  const file = isCreatedOntology(meta)
    ? `None: a named graph (${tile.path.split('/').pop()}.ttl to download)`
    : tile.path.split('/').pop() || tile.path;
  return (
    <article className="min-w-0 flex-1" aria-label={tile.name}>
      <div className="access-policy-page access-instance-page ontology-term-page" data-ontology-details={tile.path}>
        <section className="access-policy-editor access-policy-editor-sections" aria-label={`Ontology ${tile.name}`}>
          <Card>
            <div className="account-profile-form-grid">
              {readOnlyText('ontology-iri', 'IRI', iri)}
              {readOnlyText('ontology-description', 'Description', tile.description || '', true)}
              {readOnlyText('ontology-file', 'File', file)}
              {readOnlyText('ontology-module', 'Module', tile.moduleName)}
              {readOnlyText('ontology-source', 'Source', record?.source || 'Module')}
              {readOnlyText('ontology-imports', 'Imports', (meta?.imports || []).join('\n'), true)}
              {readOnlyText('ontology-license', 'License', meta?.license || '')}
              {readOnlyText('ontology-contributors', 'Contributors', (meta?.contributors || []).join(', '))}
              {readOnlyText('ontology-date', 'Date', meta?.date || '')}
              {readOnlyText('ontology-modified-by', 'Last Modified by', '')}
              {readOnlyText('ontology-modified-at', 'Last Modified At', '')}
            </div>
          </Card>
        </section>
      </div>
    </article>
  );
}

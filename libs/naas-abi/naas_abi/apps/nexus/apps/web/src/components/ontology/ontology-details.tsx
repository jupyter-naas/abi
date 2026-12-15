'use client';

/**
 * One ontology's Details tab, laid out like a term page: header, then read-only fields.
 */
import type { ReactNode } from 'react';
import { Card } from '@/components/ui/card';
import { InstanceHeader } from '@/components/access/instance-header';
import { dashboardOntologies, type DashboardTile, type OntologyDeclaration } from '@/lib/ontology-dashboard';
import { isCreatedOntology } from '@/lib/ontology-create';
import type { OntologyFileMeta, OntologyRecord } from '@/lib/ontology-page';
import { cn } from '@/lib/utils';
import { CreatedOntologyActions } from './created-ontology-actions';
import { OntologyIconPicker } from './ontology-icon-picker';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import '@/app/account/profile/profile.css';
import '@/components/access/instance-header.css';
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
  const actions: ReactNode = (
    <>
      {isCreatedOntology(meta) ? <CreatedOntologyActions path={tile.path} name={tile.name} /> : null}
      <button
        type="button"
        className="org-settings-primary-button"
        data-action="save-ontology"
        disabled
        title="Saving this ontology is not available yet"
      >
        Save
      </button>
    </>
  );
  return (
    <article className="min-w-0 flex-1" aria-label={tile.name}>
      <div className="access-policy-page access-instance-page ontology-term-page" data-ontology-details={tile.path}>
        <section className="access-policy-editor access-policy-editor-sections" aria-label={`Ontology ${tile.name}`}>
          <InstanceHeader
            name={tile.name}
            id={iri || null}
            badge={<span className="platform-users-badge access-policy-badge">Ontology</span>}
            avatar={(
              <div className="account-profile-avatar-wrapper ontology-term-avatar">
                <OntologyIconPicker subject={tile} />
              </div>
            )}
            actions={actions}
          />
          <Card>
            <div className="account-profile-form-grid">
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

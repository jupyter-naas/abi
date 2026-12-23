'use client';

import { useEffect, useId, useMemo, useState } from 'react';
import { CheckCircle2, XCircle } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import type { CatalogsView, PrincipalView, Simulation } from '@/lib/iam-admin/types';
import { principalLabel } from '../attachments/attachments-model';
import type { PlatformViewProps } from '../access-props';
import { suggestActions, suggestResources } from '../policies/policy-editor-model';
import { SuggestInput } from '../policies/suggest-input';
import '../policies/policies.css';
import './simulator.css';
import { headline, reasonText, simulatorPrefill, statementFacts } from './simulator-model';

/** "Can X do Y on Z?": asks IAM to explain the decision for a principal and shows the
 *  statement that decided it. An address may fill the form (`?principal=&action=&resource=`,
 *  Activity's "Authorized by", #1869): the question is asked when the person submits it. */
export function SimulatorView({ api }: PlatformViewProps) {
  const t = useTranslations('access.simulator');
  const tc = useTranslations('common');
  const text = useText();
  const [principals, setPrincipals] = useState<PrincipalView[]>([]);
  const [catalogs, setCatalogs] = useState<CatalogsView | null>(null);
  const [principalId, setPrincipalId] = useState('');
  const [action, setAction] = useState('');
  const [resource, setResource] = useState('');
  const [result, setResult] = useState<Simulation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const listId = useId();

  // The address's question, read once in the browser (the server renders an empty form).
  useEffect(() => {
    const asked = simulatorPrefill(new URLSearchParams(window.location.search));
    if (asked.principal) setPrincipalId(asked.principal);
    if (asked.action) setAction(asked.action);
    if (asked.resource) setResource(asked.resource);
  }, []);

  useEffect(() => {
    api
      .listPrincipals()
      .then((page) => setPrincipals(page.items.filter((p) => p.kind !== 'group')))
      .catch(() => setPrincipals([]));
    api
      .catalogs()
      .then(setCatalogs)
      .catch(() => setCatalogs(null));
  }, [api]);

  const actionSuggestions = useMemo(
    () => suggestActions(action, catalogs?.catalogs ?? []),
    [action, catalogs],
  );
  const resourceSuggestions = useMemo(
    () =>
      suggestResources(resource, {
        catalogs: catalogs?.catalogs ?? [],
        variables: catalogs?.variables,
        actions: action.trim() ? [action.trim()] : [],
      }),
    [resource, catalogs, action],
  );

  const run = async () => {
    setRunning(true);
    setError(null);
    try {
      setResult(
        await api.simulate({ principal_id: principalId.trim(), action: action.trim(), resource: resource.trim() }),
      );
    } catch (e) {
      setResult(null);
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setRunning(false);
    }
  };

  const ready = principalId.trim() !== '' && action.trim() !== '' && resource.trim() !== '';

  return (
    <div className="access-sim">
      <form
        className="access-sim-form"
        aria-label={t('formAria')}
        onSubmit={(event) => {
          event.preventDefault();
          if (ready) void run();
        }}
      >
        <label className="access-policy-field">
          <span>{t('askPrincipal')}</span>
          <input
            type="text"
            className="access-policy-input"
            aria-label={t('principal')}
            list={listId}
            autoComplete="off"
            placeholder={t('principalPlaceholder')}
            value={principalId}
            onChange={(event) => setPrincipalId(event.target.value)}
          />
          <datalist id={listId}>
            {principals.map((p) => (
              <option key={p.id} value={p.id}>
                {t('principalOption', { name: principalLabel(p, p.id), kind: p.kind })}
              </option>
            ))}
          </datalist>
        </label>
        <div className="access-policy-field">
          <span>{t('askAction')}</span>
          <SuggestInput
            label={t('action')}
            value={action}
            onChange={setAction}
            suggestions={actionSuggestions}
            onPick={(s) => setAction(s.value)}
            placeholder={t('actionPlaceholder')}
          />
        </div>
        <div className="access-policy-field">
          <span>{t('askResource')}</span>
          <SuggestInput
            label={tc('resource')}
            value={resource}
            onChange={setResource}
            suggestions={resourceSuggestions}
            onPick={(s) => setResource(s.value)}
            placeholder="abi:nexus:organization/<org>/nexus:workspace/<ws>/<service>:<type>/<id>"
          />
        </div>
        <button type="submit" className="access-policy-button access-policy-button-primary" disabled={!ready || running}>
          {running ? t('asking') : t('simulate')}
        </button>
      </form>

      {error && (
        <p className="access-policy-error" role="alert">
          {error}
        </p>
      )}

      {result && (
        <section
          className={result.allowed ? 'access-sim-result access-sim-allowed' : 'access-sim-result access-sim-denied'}
          aria-label={t('decision')}
        >
          <h3 className="access-sim-headline">
            {result.allowed ? <CheckCircle2 size={18} /> : <XCircle size={18} />} {text(headline(result))}
          </h3>
          <p className="access-sim-sentence">
            {t.rich('sentence', {
              allowed: result.allowed ? 'yes' : 'no',
              name: principalLabel(result.principal, result.principal.id),
              action: result.action,
              resource: result.resource,
              strong: (chunks) => <strong>{chunks}</strong>,
              code: (chunks) => <code dir="ltr">{chunks}</code>,
            })}
          </p>
          <p className="access-sim-reason">{text(reasonText(result.reason))}</p>
          {result.statement ? (
            <div className="access-sim-statement" aria-label={t('decidingStatement')}>
              <h4 className="access-sim-subtitle">{t('decidingStatement')}</h4>
              <dl className="access-sim-facts">
                {statementFacts(result.statement).map((fact) => (
                  <div key={fact.label.key}>
                    <dt>{text(fact.label)}</dt>
                    <dd>{text(fact.value)}</dd>
                  </div>
                ))}
              </dl>
              {result.statement.statement && (
                <pre dir="ltr" className="access-sim-json">{JSON.stringify(result.statement.statement, null, 2)}</pre>
              )}
            </div>
          ) : (
            <p className="access-policy-muted">{t('noStatement')}</p>
          )}
        </section>
      )}
    </div>
  );
}

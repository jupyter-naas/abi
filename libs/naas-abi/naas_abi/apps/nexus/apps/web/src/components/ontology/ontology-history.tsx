'use client';

/**
 * A workspace ontology's History tab (#2200): its versions newest first (who, when, what
 * the save did), and the one picked compared with another (terms added, removed,
 * changed), downloaded as Turtle, or restored by a writer as a new version. The list and
 * its rows follow the datasets History tab (#1687).
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import { Download, History, Loader2, RotateCcw } from 'lucide-react';
import { UserError, msg, useText, type Text } from '@/i18n/message';
import { dateTime, relativeTime } from '@/i18n/format';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import {
  compareVersions,
  listVersions,
  propertyName,
  restoreVersion,
  versionFile,
  versionSummary,
  type OntologyVersion,
  type VersionComparison,
  type VersionTermChange,
} from '@/lib/ontology-history';
import { attachmentName } from './created-ontology-actions';
import './ontology-history.css';

const PAGE = 50;
const KINDS = new Set(['ontology', 'entity', 'relationship', 'attribute', 'annotation', 'individual']);

const failureText = (error: unknown, fallback: Text): Text =>
  error instanceof UserError ? error.text : fallback;

export function OntologyHistory({
  path,
  name,
  editable,
  onRestored,
}: {
  path: string;
  name: string;
  /** The caller may change the ontology: it restores a version. */
  editable: boolean;
  onRestored: () => void;
}) {
  const t = useTranslations('ontology.history');
  const text = useText();
  const format = useFormatter();
  const [versions, setVersions] = useState<OntologyVersion[] | null>(null);
  const [next, setNext] = useState<number | null>(null);
  const [error, setError] = useState<Text | null>(null);
  const [more, setMore] = useState(false);
  const [picked, setPicked] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setError(null);
    listVersions(path, { limit: PAGE }, controller.signal)
      .then((page) => {
        if (controller.signal.aborted) return;
        setVersions(page.items);
        setNext(page.next_before);
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted) setError(failureText(failure, msg('ontology.history.loadFailed')));
      });
    return () => controller.abort();
  }, [path, reload]);

  const showMore = async () => {
    if (!next) return;
    setMore(true);
    try {
      const page = await listVersions(path, { before: next, limit: PAGE });
      setVersions((current) => [...(current ?? []), ...page.items]);
      setNext(page.next_before);
    } catch (failure) {
      setError(failureText(failure, msg('ontology.history.loadFailed')));
    } finally {
      setMore(false);
    }
  };

  const latest = versions?.[0] ?? null;
  const target = versions?.find((version) => version.id === picked) ?? latest;

  if (error && !versions) return <Notice tone="error">{text(error)}</Notice>;
  if (!versions) return <Loading label={t('loading')} />;
  if (!target) return <EmptyState framed icon={<History size={20} />} title={t('versions')} />;

  return (
    <div className="ontology-history">
      <section className="ontology-history-list" aria-label={t('versions')}>
        <ol className="ontology-history-versions">
          {versions.map((version) => {
            const current = version.id === target.id;
            return (
              <li key={version.id}>
                <button
                  type="button"
                  className="ontology-history-row"
                  aria-current={current ? 'true' : undefined}
                  data-version={version.number}
                  onClick={() => setPicked(version.id)}
                >
                  <span className="ontology-history-row-top">
                    <span className="ontology-history-number">{t('version', { number: version.number })}</span>
                    {version.id === latest?.id ? <Badge>{t('latest')}</Badge> : null}
                  </span>
                  <span className="ontology-history-summary">{text(versionSummary(version))}</span>
                  <VersionByline version={version} format={format} />
                </button>
              </li>
            );
          })}
        </ol>
        {next ? (
          <Button variant="ghost" size="sm" className="ontology-history-more" onClick={() => void showMore()} disabled={more}>
            {more ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : null}
            {t('showMore')}
          </Button>
        ) : null}
        {error ? <Notice tone="error">{text(error)}</Notice> : null}
      </section>
      <VersionDetail
        key={target.id}
        path={path}
        name={name}
        target={target}
        latest={target.id === latest?.id}
        versions={versions}
        editable={editable}
        onRestored={() => {
          setPicked(null);
          setReload((value) => value + 1);
          onRestored();
        }}
      />
    </div>
  );
}

function VersionByline({ version, format }: { version: OntologyVersion; format: ReturnType<typeof useFormatter> }) {
  const t = useTranslations('ontology.history');
  return (
    <time className="ontology-history-byline" dateTime={version.created_at} title={dateTime(format, version.created_at)}>
      {t('byOn', { author: version.author_name || t('unknownAuthor'), date: relativeTime(format, version.created_at) })}
    </time>
  );
}

function VersionDetail({
  path,
  name,
  target,
  latest,
  versions,
  editable,
  onRestored,
}: {
  path: string;
  name: string;
  target: OntologyVersion;
  latest: boolean;
  versions: OntologyVersion[];
  editable: boolean;
  onRestored: () => void;
}) {
  const t = useTranslations('ontology.history');
  const text = useText();
  const format = useFormatter();
  // The version compared with: the one before by default (none before version 1).
  const before = versions.find((version) => version.number === target.number - 1)?.id ?? null;
  const [base, setBase] = useState<string | null>(null);
  // Past the versions loaded, the one before is still the server's default ('').
  const shownBase = base ?? before ?? '';
  const [comparison, setComparison] = useState<VersionComparison | null>(null);
  const [failed, setFailed] = useState<Text | null>(null);
  const [busy, setBusy] = useState<'download' | 'restore' | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [restoreError, setRestoreError] = useState<Text | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setComparison(null);
    setFailed(null);
    compareVersions(path, target.id, base, controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) setComparison(result);
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted) setFailed(failureText(failure, msg('ontology.history.compareFailed')));
      });
    return () => controller.abort();
  }, [path, target.id, base]);

  const download = async () => {
    setBusy('download');
    try {
      const { blob, disposition } = await versionFile(path, target.id);
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = attachmentName(disposition, `${name}-v${target.number}.ttl`);
      link.click();
      URL.revokeObjectURL(url);
    } catch (failure) {
      toast.error(msg('ontology.history.downloadFailed'), failure instanceof UserError ? failure.text : undefined);
    } finally {
      setBusy(null);
    }
  };

  const restore = async () => {
    setBusy('restore');
    setRestoreError(null);
    try {
      const result = await restoreVersion(path, target.id);
      setConfirming(false);
      if (result.changed) toast.success(msg('ontology.history.restored', { number: target.number }));
      else toast.success(msg('ontology.history.unchanged', { name }));
      onRestored();
    } catch (failure) {
      setRestoreError(failureText(failure, msg('ontology.history.restoreFailed')));
    } finally {
      setBusy(null);
    }
  };

  const others = useMemo(() => versions.filter((version) => version.number < target.number), [versions, target.number]);

  return (
    <section className="ontology-history-detail" aria-label={t('version', { number: target.number })}>
      <header className="ontology-history-detail-head">
        <div className="min-w-0">
          <h3 className="ontology-history-detail-title">{t('version', { number: target.number })}</h3>
          <p className="ontology-history-summary">{text(versionSummary(target))}</p>
          <VersionByline version={target} format={format} />
        </div>
        <div className="ontology-history-actions">
          {/* The latest is the ontology itself: the heading downloads it. */}
          {!latest ? (
            <Button size="sm" variant="secondary" onClick={() => void download()} disabled={busy !== null}>
              {busy === 'download' ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : <Download size={14} aria-hidden="true" />}
              {t('download')}
            </Button>
          ) : null}
          {editable && !latest ? (
            <Button size="sm" onClick={() => { setRestoreError(null); setConfirming(true); }} disabled={busy !== null}>
              <RotateCcw size={14} aria-hidden="true" />
              {t('restore')}
            </Button>
          ) : null}
        </div>
      </header>

      <label className="ontology-history-base">
        <span>{t('comparedWith')}</span>
        <select
          className="ontology-history-select"
          value={shownBase}
          disabled={target.number === 1}
          onChange={(event) => setBase(event.target.value || null)}
        >
          {target.number === 1 ? <option value="">{t('nothingBefore')}</option> : null}
          {target.number > 1 && !before ? <option value="">{t('version', { number: target.number - 1 })}</option> : null}
          {others.map((version) => (
            <option key={version.id} value={version.id}>
              {t('version', { number: version.number })}
            </option>
          ))}
        </select>
      </label>

      {failed ? (
        <Notice tone="error">{text(failed)}</Notice>
      ) : !comparison ? (
        <Loading label={t('comparing')} />
      ) : (
        <Changes comparison={comparison} />
      )}

      <ConfirmDialog
        open={confirming}
        title={t('restoreTitle', { number: target.number })}
        description={t('restoreDescription', { name, number: target.number })}
        confirmLabel={t('restoreConfirm')}
        destructive={false}
        busy={busy === 'restore'}
        error={restoreError ? text(restoreError) : undefined}
        onConfirm={() => void restore()}
        onCancel={() => setConfirming(false)}
      />
    </section>
  );
}

function Changes({ comparison }: { comparison: VersionComparison }) {
  const t = useTranslations('ontology.history');
  const kinds = useTranslations('ontology.dashboard.kinds');
  const text = useText();
  const kindOf = useCallback((type: string) => (KINDS.has(type) ? kinds(type as 'entity') : type), [kinds]);
  const groups: { id: 'added' | 'removed' | 'changed'; items: VersionTermChange[] }[] = [
    { id: 'added', items: comparison.added },
    { id: 'removed', items: comparison.removed },
    { id: 'changed', items: comparison.changed },
  ];
  const shown = groups.filter((group) => group.items.length > 0);
  return (
    <div className="ontology-history-changes">
      {shown.length === 0 ? <p className="ontology-history-quiet">{t('noTermChanged')}</p> : null}
      {shown.map((group) => (
        <section key={group.id} className="ontology-history-group" data-change={group.id}>
          <h4 className="ontology-history-group-title">
            {t(group.id)} <span className="ontology-history-count">{group.items.length}</span>
          </h4>
          <ul className="ontology-history-terms">
            {group.items.map((term) => (
              <li key={term.iri} className="ontology-history-term" title={term.iri}>
                <span className="ontology-history-term-name">{term.label || term.iri}</span>
                <span className="ontology-history-term-kind">{kindOf(term.type)}</span>
                {term.properties.length ? (
                  <span className="ontology-history-term-properties">
                    {term.properties.map((iri) => {
                      const word = propertyName(iri);
                      return typeof word === 'string' ? word : text(word);
                    }).join(', ')}
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ))}
      <p className="ontology-history-quiet">
        {t('triples', { added: comparison.triples_added, removed: comparison.triples_removed })}
      </p>
    </div>
  );
}

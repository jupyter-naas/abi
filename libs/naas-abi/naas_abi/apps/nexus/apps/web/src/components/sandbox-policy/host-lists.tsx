'use client';

/**
 * The lists of a sandbox policy, the organization's and the workspace's pages share them:
 * host patterns (blocked hosts, the boundary) and allowed hosts. Each row has a remove
 * button; the form under the list adds one entry. Nothing is saved here: the page saves the
 * whole policy.
 */
import { useId, useState, type FormEvent } from 'react';
import { Plus, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import {
  DEFAULT_PORT,
  parseBinaries,
  parseHostPort,
  patternLabel,
  sameHostPort,
  type Access,
  type AllowedEntry,
  type HostPatternEntry,
  type Protocol,
} from '@/lib/agent-sessions/sandbox-policy';
import './sandbox-policy.css';

function EmptyLine({ text }: { text: string }) {
  return <p className="sandbox-policy-list-empty">{text}</p>;
}

function RemoveButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <Button size="icon" variant="ghost" aria-label={label} title={label} onClick={onClick}>
      <X size={14} aria-hidden="true" />
    </Button>
  );
}

export function PatternListEditor({
  entries,
  onChange,
  readOnly = false,
  emptyText,
  addLabel,
  testId,
}: {
  entries: HostPatternEntry[];
  onChange: (entries: HostPatternEntry[]) => void;
  readOnly?: boolean;
  emptyText: string;
  addLabel: string;
  testId?: string;
}) {
  const t = useTranslations('settings.sandboxPolicy.lists');
  const tCommon = useTranslations('common');
  const inputId = useId();
  const [text, setText] = useState('');
  const [error, setError] = useState<string | null>(null);

  const add = (event: FormEvent) => {
    event.preventDefault();
    const parsed = parseHostPort(text);
    if ('error' in parsed) {
      setError(parsed.error);
      return;
    }
    if (entries.some((entry) => sameHostPort(entry, parsed))) {
      setError(t('duplicate'));
      return;
    }
    onChange([...entries, parsed]);
    setText('');
    setError(null);
  };

  return (
    <div className="sandbox-policy-list" data-testid={testId}>
      {entries.length === 0 ? (
        <EmptyLine text={emptyText} />
      ) : (
        <ul className="sandbox-policy-list-rows">
          {entries.map((entry, index) => (
            <li key={`${entry.host}:${entry.port ?? '*'}`} className="sandbox-policy-list-row" data-host={entry.host}>
              <span className="sandbox-policy-list-host">{patternLabel(entry)}</span>
              {!readOnly && (
                <RemoveButton
                  label={t('remove', { label: patternLabel(entry) })}
                  onClick={() => onChange(entries.filter((_, i) => i !== index))}
                />
              )}
            </li>
          ))}
        </ul>
      )}
      {!readOnly && (
        <form className="sandbox-policy-add" onSubmit={add}>
          <Field
            label={addLabel}
            htmlFor={inputId}
            hint={t('patternHint')}
            error={error}
            className="sandbox-policy-add-host"
          >
            <Input
              id={inputId}
              value={text}
              placeholder="*.example.com"
              onChange={(e) => setText(e.target.value)}
            />
          </Field>
          <Button type="submit" size="sm" variant="secondary" className="sandbox-policy-add-button">
            <Plus size={14} aria-hidden="true" />
            {tCommon('add')}
          </Button>
        </form>
      )}
    </div>
  );
}

function allowedLabel(entry: AllowedEntry): string {
  return `${entry.host}:${entry.port}`;
}

export function AllowedEntryLine({ entry }: { entry: AllowedEntry }) {
  const t = useTranslations('settings.sandboxPolicy.lists');
  return (
    <span className="sandbox-policy-allowed">
      <span className="sandbox-policy-list-host">{allowedLabel(entry)}</span>
      <Badge variant="outline">{entry.protocol === 'tcp' ? 'TCP' : t('http', { access: entry.access })}</Badge>
      <span className="sandbox-policy-allowed-binaries">
        {entry.binaries.length ? entry.binaries.join(', ') : t('defaultProcesses')}
      </span>
      {entry.note && <span className="sandbox-policy-allowed-note">{entry.note}</span>}
    </span>
  );
}

export function AllowedListEditor({
  entries,
  onChange,
  readOnly = false,
  emptyText,
  testId,
}: {
  entries: AllowedEntry[];
  onChange: (entries: AllowedEntry[]) => void;
  readOnly?: boolean;
  emptyText: string;
  testId?: string;
}) {
  const t = useTranslations('settings.sandboxPolicy.lists');
  const tCommon = useTranslations('common');
  const ids = { host: useId(), protocol: useId(), access: useId(), binaries: useId(), note: useId() };
  const [host, setHost] = useState('');
  const [protocol, setProtocol] = useState<Protocol>('rest');
  const [access, setAccess] = useState<Access>('read-write');
  const [binaries, setBinaries] = useState('');
  const [note, setNote] = useState('');
  const [error, setError] = useState<{ field: 'host' | 'binaries'; message: string } | null>(null);

  const add = (event: FormEvent) => {
    event.preventDefault();
    const parsed = parseHostPort(host);
    if ('error' in parsed) {
      setError({ field: 'host', message: parsed.error });
      return;
    }
    const paths = parseBinaries(binaries);
    if ('error' in paths) {
      setError({ field: 'binaries', message: paths.error });
      return;
    }
    const entry: AllowedEntry = {
      host: parsed.host,
      port: parsed.port ?? DEFAULT_PORT,
      binaries: paths,
      protocol,
      access: protocol === 'tcp' ? 'full' : access,
      note: note.trim(),
    };
    if (entries.some((e) => e.host === entry.host && e.port === entry.port)) {
      setError({ field: 'host', message: t('duplicateHostPort') });
      return;
    }
    onChange([...entries, entry]);
    setHost('');
    setBinaries('');
    setNote('');
    setError(null);
  };

  return (
    <div className="sandbox-policy-list" data-testid={testId}>
      {entries.length === 0 ? (
        <EmptyLine text={emptyText} />
      ) : (
        <ul className="sandbox-policy-list-rows">
          {entries.map((entry, index) => (
            // Two entries for one host and port can differ (an approval adds one for each process).
            <li key={`${index}:${entry.host}:${entry.port}`} className="sandbox-policy-list-row" data-host={entry.host}>
              <AllowedEntryLine entry={entry} />
              {!readOnly && (
                <RemoveButton
                  label={t('remove', { label: allowedLabel(entry) })}
                  onClick={() => onChange(entries.filter((_, i) => i !== index))}
                />
              )}
            </li>
          ))}
        </ul>
      )}
      {!readOnly && (
        <form className="sandbox-policy-add sandbox-policy-add-allowed" onSubmit={add}>
          <Field
            label={t('host')}
            htmlFor={ids.host}
            hint={t('hostHint')}
            error={error?.field === 'host' ? error.message : null}
            className="sandbox-policy-add-host"
          >
            <Input id={ids.host} value={host} placeholder="api.example.com" onChange={(e) => setHost(e.target.value)} />
          </Field>
          <Field label={t('protocol')} htmlFor={ids.protocol}>
            <Select id={ids.protocol} value={protocol} onChange={(e) => setProtocol(e.target.value as Protocol)}>
              <option value="rest">HTTP</option>
              <option value="tcp">TCP</option>
            </Select>
          </Field>
          <Field label={tCommon('access')} htmlFor={ids.access}>
            <Select
              id={ids.access}
              value={protocol === 'tcp' ? 'full' : access}
              disabled={protocol === 'tcp'}
              onChange={(e) => setAccess(e.target.value as Access)}
            >
              <option value="read-only">{tCommon('readOnly')}</option>
              <option value="read-write">{tCommon('readAndWrite')}</option>
              <option value="full">{t('full')}</option>
            </Select>
          </Field>
          <Field
            label={tCommon('processes')}
            htmlFor={ids.binaries}
            hint={t('processesHint')}
            error={error?.field === 'binaries' ? error.message : null}
            className="sandbox-policy-add-wide"
          >
            <Input
              id={ids.binaries}
              value={binaries}
              placeholder="/usr/bin/curl"
              onChange={(e) => setBinaries(e.target.value)}
            />
          </Field>
          <Field label={t('note')} htmlFor={ids.note} className="sandbox-policy-add-wide">
            <Input id={ids.note} value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <Button type="submit" size="sm" variant="secondary" className="sandbox-policy-add-button">
            <Plus size={14} aria-hidden="true" />
            {tCommon('add')}
          </Button>
        </form>
      )}
    </div>
  );
}

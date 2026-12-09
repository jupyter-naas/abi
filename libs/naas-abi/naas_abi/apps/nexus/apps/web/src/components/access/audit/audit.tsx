'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { IamAdminError } from '@/lib/iam-admin/api';
import type { AuditEntry, AuditType } from '@/lib/iam-admin/types';
import type { PlatformViewProps } from '../access-props';
import './audit.css';

/** The outcome of one change: its request, then whether it succeeded or failed. */
export function outcome(entry: AuditEntry): string {
  if (entry.phase === 'failed') return entry.error ? `failed (${entry.error})` : 'failed';
  if (entry.phase === 'succeeded') return 'succeeded';
  return 'requested';
}

/** A type's own name, the last segment of its IRI: `PolicyAttachmentChange`. */
export function typeName(uri: string | undefined): string {
  if (!uri) return '';
  return uri.replace(/\/+$/, '').split('/').pop() ?? uri;
}

/** The name the API gives a type ("Other change" for `abi:AdminChange`), else its own. */
export function typeLabel(uri: string | undefined, types: AuditType[]): string {
  return types.find((t) => t.uri === uri)?.label ?? typeName(uri);
}

/** Entries whose operation contains `operation` (case-insensitive). */
export function filterByOperation(entries: AuditEntry[], operation: string): AuditEntry[] {
  const needle = operation.trim().toLowerCase();
  return needle ? entries.filter((e) => e.operation.toLowerCase().includes(needle)) : entries;
}

/** Every administration change, IAM's and the System app's, newest first, as the event log
 *  records them (one type per kind of change, "Other change" for an earlier release's
 *  operation, #1866). A change is on record before it happens. */
export function AuditView({ api, nonce }: PlatformViewProps) {
  const [entries, setEntries] = useState<AuditEntry[] | null>(null);
  const [types, setTypes] = useState<AuditType[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [operation, setOperation] = useState('');
  const [resource, setResource] = useState('');
  const [type, setType] = useState('');

  const load = useCallback(async () => {
    try {
      const found = await api.audit({
        resource_id: resource.trim() || undefined,
        type: type || undefined,
        limit: 200,
      });
      setEntries(found.items);
      setTypes(found.types ?? []);
      setError(null);
    } catch (e) {
      setError(e instanceof IamAdminError ? e.message : String(e));
    }
  }, [api, resource, type]);

  useEffect(() => {
    void load();
  }, [load, nonce]);

  const shown = useMemo(() => filterByOperation(entries ?? [], operation), [entries, operation]);

  return (
    <div className="access-audit">
      <div className="access-audit-filters">
        <select className="access-input" aria-label="Type" value={type} onChange={(e) => setType(e.target.value)}>
          <option value="">Every type of change</option>
          {types.map((t) => (
            <option key={t.uri} value={t.uri}>
              {t.label}
            </option>
          ))}
        </select>
        <input className="access-input" aria-label="Operation" placeholder="Operation (attach, key…)" value={operation} onChange={(e) => setOperation(e.target.value)} />
        <input className="access-input access-input-grow" aria-label="Resource id" placeholder="Resource id (exact)" value={resource} onChange={(e) => setResource(e.target.value)} />
      </div>
      {error && <p className="access-source-note" role="alert">{error}</p>}
      {entries === null && !error && <p className="access-empty">Loading…</p>}
      {entries !== null && (
        <div className="access-table-wrap">
          <table className="access-table">
            <thead>
              <tr>
                <th>When</th>
                <th>Actor</th>
                <th>Type</th>
                <th>Service</th>
                <th>Operation</th>
                <th>Resource</th>
                <th>Detail</th>
                <th>Outcome</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((entry, i) => (
                <tr key={`${entry.at}-${i}`} className="access-table-row" data-phase={entry.phase}>
                  <td>{new Date(entry.at).toLocaleString()}</td>
                  <td>{entry.actor || entry.actor_id}</td>
                  <td title={entry.type}>{typeLabel(entry.type, types) || '–'}</td>
                  <td className="access-mono">{entry.service || '–'}</td>
                  <td className="access-mono">{entry.operation}</td>
                  <td className="access-mono">{entry.resource_id}</td>
                  <td>{entry.detail || '–'}</td>
                  <td className={entry.phase === 'failed' ? 'access-audit-failed' : undefined}>{outcome(entry)}</td>
                </tr>
              ))}
              {shown.length === 0 && (
                <tr>
                  <td colSpan={8} className="access-empty">No changes recorded.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

'use client';

import { useState, useEffect, useCallback, useRef } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { useFormatter, useTranslations } from 'next-intl';
import { useText, UserError } from '@/i18n/message';
import { dateTime, fileSize } from '@/i18n/format';
import { OntologyMenuBar } from '@/components/ontology/ontology-menu-bar';
import { Header } from '@/components/shell/header';
import {
  AlertCircle,
  Box,
  CheckCircle2,
  Clock,
  FileText,
  Link2,
  Loader2,
  Upload,
  X,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { useOntologyStore } from '@/stores/ontology';
import { useWorkspaceStore } from '@/stores/workspace';
import { getWorkspacePath } from '@/components/shell/sidebar/utils';
import { KpiCard } from '@/components/ui/kpi-card';
import { toast } from '@/components/ui/toast';

const ACCEPTED_EXTENSIONS = ['.ttl', '.owl', '.rdf', '.n3', '.nt'];

function isAcceptedFile(name: string): boolean {
  const ext = `.${name.split('.').pop()?.toLowerCase() ?? ''}`;
  return ACCEPTED_EXTENSIONS.includes(ext);
}

type ImportStatus = 'processing' | 'done' | 'error';

interface ImportRecord {
  id: string;
  filename: string;
  ontologyName: string;
  classes: number;
  properties: number;
  status: ImportStatus;
  createdAt: string;
  error?: string;
}

function storageKey(workspaceId: string) {
  return `ontology-imports-${workspaceId}`;
}

function loadRecords(workspaceId: string): ImportRecord[] {
  try {
    const raw = localStorage.getItem(storageKey(workspaceId));
    return raw ? (JSON.parse(raw) as ImportRecord[]) : [];
  } catch {
    return [];
  }
}

function saveRecords(workspaceId: string, records: ImportRecord[]) {
  try {
    localStorage.setItem(storageKey(workspaceId), JSON.stringify(records));
  } catch {}
}

function StatusBadge({ status, error }: { status: ImportStatus; error?: string }) {
  const t = useTranslations('ontology.importPage.status');
  const tCommon = useTranslations('common');
  if (status === 'processing') {
    return (
      <span className="flex items-center gap-1.5 text-sm text-muted-foreground">
        <Loader2 size={13} className="animate-spin" />
        {t('processing')}
      </span>
    );
  }
  if (status === 'error') {
    return (
      <span className="flex items-center gap-1.5 text-sm text-red-500" title={error}>
        <AlertCircle size={13} />
        {tCommon('error')}
      </span>
    );
  }
  return (
    <span className="flex items-center gap-1.5 text-sm text-green-600">
      <CheckCircle2 size={13} />
      {tCommon('done')}
    </span>
  );
}

export default function OntologyImportPage() {
  const t = useTranslations('ontology.importPage');
  const tc = useTranslations('common');
  const text = useText();
  const format = useFormatter();
  const params = useParams();
  const router = useRouter();
  const workspaceId = params.workspaceId as string;
  const { currentWorkspaceId } = useWorkspaceStore();
  const importReferenceFromContent = useOntologyStore((state) => state.importReferenceFromContent);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [dragOver, setDragOver] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);
  const [records, setRecords] = useState<ImportRecord[]>([]);
  useEffect(() => {
    setRecords(loadRecords(workspaceId));
  }, [workspaceId]);

  const handleFiles = useCallback((files: FileList | null) => {
    if (!files || files.length === 0) return;
    const f = files[0];
    if (!isAcceptedFile(f.name)) {
      setFileError(t('unsupported', { formats: ACCEPTED_EXTENSIONS.join(', ') }));
      return;
    }
    setFileError(null);
    setFile(f);
  }, [t]);

  const handleDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setDragOver(false);
    handleFiles(e.dataTransfer.files);
  }, [handleFiles]);

  const clearFile = useCallback(() => {
    setFile(null);
    setFileError(null);
    if (fileInputRef.current) fileInputRef.current.value = '';
  }, []);

  const handleImport = useCallback(async () => {
    if (!file || importing) return;

    const recordId = `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
    setImporting(true);

    const newRecord: ImportRecord = {
      id: recordId,
      filename: file.name,
      ontologyName: '',
      classes: 0,
      properties: 0,
      status: 'processing',
      createdAt: new Date().toISOString(),
    };
    setRecords((prev) => {
      const next = [newRecord, ...prev];
      saveRecords(workspaceId, next);
      return next;
    });

    try {
      const content = await file.text();
      const ontology = await importReferenceFromContent(content, file.name);
      if (!ontology) throw new Error(t('importFailedFallback'));

      const classes = ontology.classes?.length ?? 0;
      const properties = ontology.properties?.length ?? 0;
      setRecords((prev) => {
        const next = prev.map((r) =>
          r.id === recordId
            ? { ...r, status: 'done' as const, ontologyName: ontology.name, classes, properties }
            : r,
        );
        saveRecords(workspaceId, next);
        return next;
      });

      toast.success(t('complete'), t('completeDetail', { name: ontology.name, classes, properties }));
      clearFile();
    } catch (err) {
      // The catalog's message, or what the API said.
      const msg = err instanceof UserError ? text(err.text) : err instanceof Error ? err.message : t('failed');
      setRecords((prev) => {
        const next = prev.map((r) =>
          r.id === recordId ? { ...r, status: 'error' as const, error: msg } : r,
        );
        saveRecords(workspaceId, next);
        return next;
      });
      toast.error(t('failed'), msg);
    } finally {
      setImporting(false);
    }
  }, [file, importing, workspaceId, importReferenceFromContent, clearFile, t, text]);

  const lastDone = records.find((r) => r.status === 'done');

  return (
    <div className="flex h-full flex-col">
      <Header title={t('title')} nav={<OntologyMenuBar />} />
      <div className="flex flex-1 overflow-hidden">
        <div className="flex flex-1 flex-col overflow-hidden">
          <div className="flex-1 overflow-y-auto px-6 py-6">
            <div className="mx-auto max-w-3xl space-y-8">

              {/* Drop zone */}
              <div className="space-y-4">
                <div>
                  <h2 className="text-base font-semibold">{t('title')}</h2>
                  <p className="mt-0.5 text-sm text-muted-foreground">
                    {t('intro')}
                  </p>
                </div>

                {!file ? (
                  <div
                    onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
                    onDragLeave={() => setDragOver(false)}
                    onDrop={handleDrop}
                    onClick={() => fileInputRef.current?.click()}
                    className={cn(
                      'flex cursor-pointer flex-col items-center justify-center gap-3 rounded-lg border-2 border-dashed px-6 py-12 transition-colors',
                      dragOver
                        ? 'border-foreground bg-muted/30'
                        : 'border-border hover:border-muted-foreground hover:bg-muted/10',
                    )}
                  >
                    <Upload size={28} className="text-muted-foreground" />
                    <div className="text-center">
                      <p className="text-sm font-medium">{t('drop')}</p>
                      <p className="mt-1 text-xs text-muted-foreground">
                        {t('browse', { formats: ACCEPTED_EXTENSIONS.join(', ') })}
                      </p>
                    </div>
                  </div>
                ) : (
                  <div className="flex items-center gap-3 rounded-lg border bg-muted/20 px-4 py-3">
                    <FileText size={16} className="shrink-0 text-muted-foreground" />
                    <span className="min-w-0 flex-1 truncate text-sm font-medium">{file.name}</span>
                    <span className="shrink-0 text-xs text-muted-foreground">
                      {fileSize(format, file.size)}
                    </span>
                    <button
                      type="button"
                      onClick={clearFile}
                      className="shrink-0 rounded p-0.5 text-muted-foreground hover:text-foreground"
                      title={t('removeFile')}
                    >
                      <X size={14} />
                    </button>
                  </div>
                )}

                <input
                  ref={fileInputRef}
                  type="file"
                  accept={ACCEPTED_EXTENSIONS.join(',')}
                  className="hidden"
                  onChange={(e) => handleFiles(e.target.files)}
                />

                {fileError && (
                  <p className="flex items-center gap-2 text-sm text-red-500">
                    <AlertCircle size={14} />
                    {fileError}
                  </p>
                )}
              </div>

              {/* Result preview */}
              {lastDone && (
                <div className="grid grid-cols-2 gap-3">
                  <KpiCard label={tc('classes')} value={format.number(lastDone.classes)} icon={Box} />
                  <KpiCard label={tc('objectProperties')} value={format.number(lastDone.properties)} icon={Link2} />
                </div>
              )}

              {/* Action */}
              {file && (
                <div className="flex items-center gap-3">
                  <button
                    type="button"
                    onClick={() => void handleImport()}
                    disabled={importing}
                    className={cn(
                      'flex items-center gap-2 rounded-md bg-foreground px-4 py-2 text-sm font-medium text-background transition-opacity hover:opacity-90',
                      importing && 'cursor-not-allowed opacity-50',
                    )}
                  >
                    {importing ? (
                      <>
                        <Loader2 size={14} className="animate-spin" />
                        {t('importing')}
                      </>
                    ) : (
                      <>
                        <Upload size={14} />
                        {tc('import')}
                      </>
                    )}
                  </button>
                  <button
                    type="button"
                    onClick={() => router.push(getWorkspacePath(currentWorkspaceId, '/ontology?view=network'))}
                    className="rounded-md border px-4 py-2 text-sm font-medium transition-colors hover:bg-muted"
                  >
                    {tc('done')}
                  </button>
                </div>
              )}

              {/* Import history */}
              {records.length > 0 && (
                <div className="space-y-3">
                  <h3 className="text-sm font-semibold uppercase tracking-wide text-muted-foreground">
                    {t('history')}
                  </h3>
                  <div className="overflow-hidden rounded-lg border">
                    <table className="w-full text-sm">
                      <thead>
                        <tr className="border-b bg-muted/30">
                          <th className="px-4 py-2.5 text-left font-medium text-muted-foreground">{tc('date')}</th>
                          <th className="px-4 py-2.5 text-left font-medium text-muted-foreground">{tc('file')}</th>
                          <th className="px-4 py-2.5 text-left font-medium text-muted-foreground">{tc('ontology')}</th>
                          <th className="px-4 py-2.5 text-right font-medium text-muted-foreground">{tc('classes')}</th>
                          <th className="px-4 py-2.5 text-right font-medium text-muted-foreground">{t('columns.properties')}</th>
                          <th className="px-4 py-2.5 text-left font-medium text-muted-foreground">{tc('status')}</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y">
                        {records.map((rec) => (
                          <tr key={rec.id} className="hover:bg-muted/20">
                            <td className="px-4 py-3 text-muted-foreground">
                              <span className="flex items-center gap-1.5">
                                <Clock size={12} />
                                {dateTime(format, rec.createdAt)}
                              </span>
                            </td>
                            <td className="max-w-[160px] truncate px-4 py-3 font-mono text-xs">
                              {rec.filename}
                            </td>
                            <td className="px-4 py-3">
                              {rec.ontologyName || <span className="text-muted-foreground">—</span>}
                            </td>
                            <td className="px-4 py-3 text-right">
                              {rec.status === 'done' ? (
                                <span className="font-medium">{format.number(rec.classes)}</span>
                              ) : (
                                <span className="text-muted-foreground">—</span>
                              )}
                            </td>
                            <td className="px-4 py-3 text-right">
                              {rec.status === 'done' ? (
                                <span className="font-medium">{format.number(rec.properties)}</span>
                              ) : (
                                <span className="text-muted-foreground">—</span>
                              )}
                            </td>
                            <td className="px-4 py-3">
                              <StatusBadge status={rec.status} error={rec.error} />
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

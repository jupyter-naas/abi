'use client';

/**
 * File › Import Ontology (#2199): an ontology file is saved in the workspace, every triple of
 * it at the IRI it declares, listed in the catalog for its members, then opened. The formats
 * and the size accepted come from the server and are said before a file is chosen; what the
 * server refuses (a file that does not parse, an IRI taken) is said as it answers.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { useFormatter, useTranslations } from 'next-intl';
import { AlertCircle, FileText, Loader2, Upload, X } from 'lucide-react';
import { useText } from '@/i18n/message';
import { fileSize } from '@/i18n/format';
import { OntologyMenuBar } from '@/components/ontology/ontology-menu-bar';
import { Header } from '@/components/shell/header';
import { getWorkspacePath } from '@/components/shell/sidebar/utils';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { toast } from '@/components/ui/toast';
import { dashboardRoute } from '@/lib/ontology-dashboard';
import {
  failureText,
  importFileError,
  importLimits,
  importOntologyFile,
  type ImportLimits,
} from '@/lib/ontology-edit';
import { cn } from '@/lib/utils';
import { useOntologyStore } from '@/stores/ontology';
import { useWorkspaceStore } from '@/stores/workspace';

export default function OntologyImportPage() {
  const t = useTranslations('ontology.importPage');
  const tc = useTranslations('common');
  const text = useText();
  const format = useFormatter();
  const router = useRouter();
  const workspaceId = useWorkspaceStore((state) => state.currentWorkspaceId);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [limits, setLimits] = useState<ImportLimits | null>(null);
  const [limitsError, setLimitsError] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);

  useEffect(() => {
    let cancelled = false;
    importLimits()
      .then((found) => { if (!cancelled) setLimits(found); })
      .catch((err) => { if (!cancelled) setLimitsError(text(failureText(err) ?? t('limitsFailed'))); });
    return () => { cancelled = true; };
  }, [t, text]);

  const formats = limits?.formats.join(', ') ?? '';
  const maxSize = limits ? fileSize(format, limits.maxBytes) : '';

  const choose = useCallback((files: FileList | null) => {
    const chosen = files?.[0];
    if (!chosen) return;
    const refused = importFileError(chosen, limits);
    setError(refused ? t(refused, { formats, size: maxSize }) : null);
    setFile(refused ? null : chosen);
  }, [limits, formats, maxSize, t]);

  const clear = useCallback(() => {
    setFile(null);
    setError(null);
    if (fileInputRef.current) fileInputRef.current.value = '';
  }, []);

  const submit = useCallback(async () => {
    if (!file || importing) return;
    setImporting(true);
    setError(null);
    try {
      const made = await importOntologyFile(file);
      toast.success(t('complete'), t('completeDetail', { name: made.label, classes: made.classes, properties: made.properties }));
      useOntologyStore.setState((state) => ({ graphRefreshTrigger: state.graphRefreshTrigger + 1 }));
      router.push(getWorkspacePath(workspaceId, `/ontology?${dashboardRoute('', made.path)}`));
    } catch (err) {
      setError(text(failureText(err) ?? t('failed')));
      setImporting(false);
    }
  }, [file, importing, router, t, text, workspaceId]);

  return (
    <div className="flex h-full flex-col">
      <Header title={t('title')} nav={<OntologyMenuBar />} />
      <div className="flex-1 overflow-y-auto px-6 py-6">
        <div className="mx-auto max-w-3xl space-y-4">
          <div>
            <h2 className="text-base font-semibold">{t('title')}</h2>
            <p className="mt-0.5 text-sm text-muted-foreground">{t('intro')}</p>
          </div>

          {!file ? (
            <button
              type="button"
              onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
              onDragLeave={() => setDragOver(false)}
              onDrop={(e) => { e.preventDefault(); setDragOver(false); choose(e.dataTransfer.files); }}
              onClick={() => fileInputRef.current?.click()}
              disabled={!limits}
              className={cn(
                'flex w-full flex-col items-center justify-center gap-3 rounded-lg border-2 border-dashed px-6 py-12 transition-colors disabled:cursor-default',
                dragOver ? 'border-foreground bg-muted/30' : 'border-border hover:border-muted-foreground hover:bg-muted/10',
              )}
            >
              <Upload size={28} className="text-muted-foreground" aria-hidden="true" />
              <span className="text-center">
                <span className="block text-sm font-medium">{t('drop')}</span>
                <span className="mt-1 block text-xs text-muted-foreground" data-import-limits="">
                  {limits ? t('browse', { formats, size: maxSize }) : limitsError ? '' : tc('loading')}
                </span>
              </span>
            </button>
          ) : (
            <div className="flex items-center gap-3 rounded-lg border bg-muted/20 px-4 py-3">
              <FileText size={16} className="shrink-0 text-muted-foreground" aria-hidden="true" />
              <span className="min-w-0 flex-1 truncate text-sm font-medium">{file.name}</span>
              <span className="shrink-0 text-xs text-muted-foreground">{fileSize(format, file.size)}</span>
              <button
                type="button"
                onClick={clear}
                disabled={importing}
                className="shrink-0 rounded p-0.5 text-muted-foreground hover:text-foreground"
                aria-label={t('removeFile')}
                title={t('removeFile')}
              >
                <X size={14} aria-hidden="true" />
              </button>
            </div>
          )}

          <input
            ref={fileInputRef}
            type="file"
            accept={limits?.formats.join(',')}
            className="hidden"
            onChange={(e) => choose(e.target.files)}
          />

          {limitsError && <Notice tone="error">{limitsError}</Notice>}
          {error && (
            <p role="alert" className="flex items-center gap-2 text-sm text-destructive">
              <AlertCircle size={14} aria-hidden="true" />
              {error}
            </p>
          )}

          {file && (
            <div className="flex items-center gap-3">
              <Button onClick={() => void submit()} disabled={importing}>
                {importing ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : <Upload size={14} aria-hidden="true" />}
                {importing ? t('importing') : tc('import')}
              </Button>
              <Button variant="secondary" onClick={clear} disabled={importing}>{tc('cancel')}</Button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

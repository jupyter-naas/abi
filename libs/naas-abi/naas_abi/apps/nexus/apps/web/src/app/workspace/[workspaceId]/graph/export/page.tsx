'use client';

import { useState, useEffect, useMemo, useCallback } from 'react';
import { useParams } from 'next/navigation';
import { useFormatter, useTranslations } from 'next-intl';
import { errorText, msg, UserError, useText, type Text } from '@/i18n/message';
import { dateTime } from '@/i18n/format';
import { GraphHeader as Header } from '@/components/graph/graph-header';
import { AlertCircle, CheckCircle2, Clock, Download, FileText, GitBranch, Loader2, RefreshCw, Tag, Users } from 'lucide-react';
import { cn } from '@/lib/utils';
import { getApiUrl } from '@/lib/config';
import { authFetch } from '@/stores/auth';
import { useKnowledgeGraphStore } from '@/stores/knowledge-graph';
import { useGraphExportStore } from '@/stores/graph-export';
import { KpiCard } from '@/components/ui/kpi-card';
import {
  exportKpisFromRecord,
  EXPORT_FORMAT_LABELS,
  type ExportFormat,
  type ExportRecord,
  type ExportStatus,
} from '@/lib/graph-export-records';

const EMPTY_RECORDS: ExportRecord[] = [];

interface ApiGraphInfo {
  id: string;
  uri: string;
  label: string;
  role_label: string;
}

interface ApiGraphPack {
  role_label: string;
  graphs: ApiGraphInfo[];
}

interface ApiGraphKpis {
  individuals: number;
  relations: number;
  properties: number;
  classes: number;
}

/** The serialization formats; their names (`EXPORT_FORMAT_LABELS`) are technical, their descriptions the catalog's. */
const FORMATS: { id: ExportFormat; extension: string }[] = [
  { id: 'ttl', extension: '.ttl' },
  { id: 'owl', extension: '.owl' },
  { id: 'nt', extension: '.nt' },
];

function StatusBadge({ status, error }: { status: ExportStatus; error?: Text }) {
  const t = useTranslations('graph.export');
  const tc = useTranslations('common');
  const text = useText();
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
      <span className="flex items-center gap-1.5 text-sm text-red-500" title={error ? text(error) : undefined}>
        <AlertCircle size={13} />
        {tc('error')}
      </span>
    );
  }
  return (
    <span className="flex items-center gap-1.5 text-sm text-green-600">
      <CheckCircle2 size={13} />
      {t('ready')}
    </span>
  );
}

export default function ExportPage() {
  const params = useParams();
  const workspaceId = params.workspaceId as string;
  const t = useTranslations('graph.export');
  const tc = useTranslations('common');
  const text = useText();
  const format = useFormatter();
  const formatKpiCount = (count?: number) => (count == null ? '—' : format.number(count));

  const { selectedGraphId } = useKnowledgeGraphStore();
  const records = useGraphExportStore(
    (state) => state.recordsByWorkspace[workspaceId] ?? EMPTY_RECORDS,
  );
  const loadWorkspaceRecords = useGraphExportStore((state) => state.loadWorkspaceRecords);
  const setExportPageActive = useGraphExportStore((state) => state.setExportPageActive);
  const startExport = useGraphExportStore((state) => state.startExport);
  const downloadExport = useGraphExportStore((state) => state.downloadExport);

  const [graphPacks, setGraphPacks] = useState<ApiGraphPack[]>([]);
  const [graphsLoading, setGraphsLoading] = useState(true);
  const [graphsError, setGraphsError] = useState<Text | null>(null);
  const [selectedFormat, setSelectedFormat] = useState<ExportFormat>('ttl');
  const [downloadingId, setDownloadingId] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<Text | null>(null);
  const [graphKpis, setGraphKpis] = useState<ApiGraphKpis | null>(null);
  const [kpisLoading, setKpisLoading] = useState(false);
  const [selectedExportUri, setSelectedExportUri] = useState<string | null>(null);

  useEffect(() => {
    loadWorkspaceRecords(workspaceId);
  }, [workspaceId, loadWorkspaceRecords]);

  useEffect(() => {
    setExportPageActive(true);
    return () => setExportPageActive(false);
  }, [setExportPageActive]);

  const allGraphs = useMemo<ApiGraphInfo[]>(() => {
    const seen = new Set<string>();
    const out: ApiGraphInfo[] = [];
    for (const pack of graphPacks) {
      for (const g of pack.graphs) {
        if (seen.has(g.uri)) continue;
        seen.add(g.uri);
        out.push(g);
      }
    }
    return out;
  }, [graphPacks]);

  const activeGraph = useMemo<ApiGraphInfo | null>(() => {
    // An explicit selection on this page wins over the workspace-wide selection.
    if (selectedExportUri) {
      const chosen = allGraphs.find((g) => g.uri === selectedExportUri);
      if (chosen) return chosen;
    }
    if (selectedGraphId) {
      const match = allGraphs.find((g) => g.id === selectedGraphId);
      if (match) return match;
    }
    return allGraphs[0] ?? null;
  }, [selectedExportUri, selectedGraphId, allGraphs]);

  const loadGraphs = useCallback(async () => {
    setGraphsLoading(true);
    setGraphsError(null);
    try {
      const res = await authFetch(
        `${getApiUrl()}/api/graph/list?workspace_id=${encodeURIComponent(workspaceId)}&include_roles=true`
      );
      if (!res.ok) throw new UserError(msg('graph.export.loadGraphsFailedStatus', { status: res.status }));
      const data = (await res.json()) as ApiGraphPack[];
      setGraphPacks(data);
    } catch (err) {
      setGraphsError(errorText(err, msg('graph.export.loadGraphsFailed')));
      setGraphPacks([]);
    } finally {
      setGraphsLoading(false);
    }
  }, [workspaceId]);

  useEffect(() => {
    void loadGraphs();
  }, [loadGraphs]);

  useEffect(() => {
    if (!activeGraph) {
      setGraphKpis(null);
      return;
    }

    let cancelled = false;
    setKpisLoading(true);
    void (async () => {
      try {
        const res = await authFetch(
          `${getApiUrl()}/api/graph/kpis?workspace_id=${encodeURIComponent(workspaceId)}&graph_uri=${encodeURIComponent(activeGraph.uri)}`
        );
        if (!res.ok) throw new Error(String(res.status));
        const data = (await res.json()) as ApiGraphKpis;
        if (!cancelled) setGraphKpis(data);
      } catch {
        if (!cancelled) setGraphKpis(null);
      } finally {
        if (!cancelled) setKpisLoading(false);
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [workspaceId, activeGraph]);

  const handleExport = useCallback(() => {
    if (!activeGraph) return;
    setDownloadError(null);
    startExport(
      workspaceId,
      { uri: activeGraph.uri, label: activeGraph.label || activeGraph.id },
      selectedFormat,
      graphKpis
        ? {
            individuals: graphKpis.individuals,
            relations: graphKpis.relations,
            properties: graphKpis.properties,
          }
        : undefined,
    );
  }, [activeGraph, selectedFormat, workspaceId, startExport, graphKpis]);

  const handleDownload = useCallback(async (record: ExportRecord) => {
    if (downloadingId) return;
    setDownloadingId(record.id);
    setDownloadError(null);
    try {
      await downloadExport(workspaceId, record);
    } catch (err) {
      setDownloadError(errorText(err, msg('graph.export.downloadFailed')));
    } finally {
      setDownloadingId(null);
    }
  }, [downloadingId, downloadExport, workspaceId]);

  const isExporting = useMemo(
    () => records.some((r) => r.status === 'processing'),
    [records]
  );

  return (
    <div className="flex h-full flex-col">
      <Header title={t('title')} />
      <div className="flex flex-1 overflow-hidden">
        <div className="flex flex-1 flex-col overflow-hidden">
          <div className="flex-1 overflow-y-auto px-6 py-6">
            {graphsLoading ? (
              <div className="flex h-full items-center justify-center">
                <Loader2 size={20} className="animate-spin text-muted-foreground" />
              </div>
            ) : graphsError ? (
              <div className="flex h-full items-center justify-center">
                <div className="max-w-md text-center">
                  <AlertCircle size={32} className="mx-auto mb-3 text-red-500" />
                  <p className="mb-2 text-sm">{text(graphsError)}</p>
                  <button
                    onClick={() => void loadGraphs()}
                    className="mx-auto flex items-center gap-2 rounded-md border px-3 py-1.5 text-sm hover:bg-muted"
                  >
                    <RefreshCw size={14} />
                    {tc('retry')}
                  </button>
                </div>
              </div>
            ) : (
              <div className="mx-auto max-w-5xl space-y-10">
                <div className="space-y-8">
                  <div>
                    <h2 className="text-base font-semibold">{t('title')}</h2>
                    <p className="mt-1 text-sm text-muted-foreground">
                      {t('intro')}
                    </p>
                  </div>

                  <div className="space-y-2">
                    <label htmlFor="export-graph" className="text-xs font-medium text-muted-foreground">
                      {tc('graph')}
                    </label>
                    {allGraphs.length > 0 ? (
                      <select
                        id="export-graph"
                        value={activeGraph?.uri ?? ''}
                        onChange={(e) => setSelectedExportUri(e.target.value)}
                        className="block w-full max-w-sm rounded-md border border-border bg-background px-3 py-1.5 text-sm focus:outline-none focus:ring-1 focus:ring-ring"
                      >
                        {allGraphs.map((g) => (
                          <option key={g.uri} value={g.uri}>
                            {g.label || g.id}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <p className="text-sm text-muted-foreground">{t('noGraph')}</p>
                    )}
                  </div>

                  {activeGraph && (
                    <div className="grid grid-cols-3 gap-4">
                      {kpisLoading ? (
                        Array.from({ length: 3 }).map((_, i) => (
                          <div key={i} className="h-[110px] animate-pulse rounded border bg-muted/30" />
                        ))
                      ) : graphKpis ? (
                        <>
                          <KpiCard
                            label={tc('individuals')}
                            value={format.number(graphKpis.individuals)}
                            hint={t('individualsHint')}
                            icon={Users}
                          />
                          <KpiCard
                            label={t('relations')}
                            value={format.number(graphKpis.relations)}
                            hint={t('relationsHint')}
                            icon={GitBranch}
                          />
                          <KpiCard
                            label={t('properties')}
                            value={format.number(graphKpis.properties)}
                            hint={t('propertiesHint')}
                            icon={Tag}
                          />
                        </>
                      ) : null}
                    </div>
                  )}

                  <div className="space-y-2">
                    <span className="text-xs font-medium text-muted-foreground">{t('format')}</span>
                    {/* One card a row on a phone: three side by side leave each a word wide. */}
                    <div className="grid grid-cols-3 gap-4 max-md:grid-cols-1">
                      {FORMATS.map(
                        ({ id: fmt, extension }) => (
                          <button
                            key={fmt}
                            type="button"
                            onClick={() => setSelectedFormat(fmt)}
                            className={cn(
                              'flex flex-col items-start rounded-lg border p-4 text-left transition-colors hover:bg-muted/50',
                              selectedFormat === fmt
                                ? 'border-foreground bg-muted/30'
                                : 'border-border'
                            )}
                          >
                            <div className="flex w-full items-center justify-between">
                              <span className="flex items-center gap-2 text-sm font-medium">
                                <FileText size={14} />
                                {EXPORT_FORMAT_LABELS[fmt]}
                              </span>
                              <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-xs text-muted-foreground">
                                {extension}
                              </span>
                            </div>
                            <p className="mt-2 text-xs leading-relaxed text-muted-foreground">{t(`formats.${fmt}`)}</p>
                          </button>
                        )
                      )}
                    </div>
                  </div>

                  <div className="space-y-2 pt-1">
                    <button
                      type="button"
                      onClick={handleExport}
                      disabled={!activeGraph || isExporting}
                      className={cn(
                        'flex items-center gap-2 rounded-md bg-foreground px-4 py-2 text-sm font-medium text-background transition-opacity hover:opacity-90',
                        (!activeGraph || isExporting) && 'cursor-not-allowed opacity-50'
                      )}
                    >
                      {isExporting ? (
                        <>
                          <Loader2 size={14} className="animate-spin" />
                          {t('exporting')}
                        </>
                      ) : (
                        <>
                          <Download size={14} />
                          {t('exportAs', { extension: FORMATS.find((item) => item.id === selectedFormat)?.extension ?? '' })}
                        </>
                      )}
                    </button>

                    <p className="text-xs text-muted-foreground">
                      {t('backgroundNote')}
                    </p>
                  </div>
                </div>

                {downloadError && (
                  <div className="rounded-md border border-red-200 bg-red-50 px-4 py-2 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/30 dark:text-red-200">
                    {text(downloadError)}
                  </div>
                )}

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
                            <th className="px-4 py-2.5 text-left font-medium text-muted-foreground">{tc('graph')}</th>
                            <th className="px-4 py-2.5 text-left font-medium text-muted-foreground">{t('format')}</th>
                            <th className="px-4 py-2.5 text-right font-medium text-muted-foreground">{tc('individuals')}</th>
                            <th className="px-4 py-2.5 text-right font-medium text-muted-foreground">{t('relations')}</th>
                            <th className="px-4 py-2.5 text-right font-medium text-muted-foreground">{t('properties')}</th>
                            <th className="px-4 py-2.5 text-left font-medium text-muted-foreground">{tc('status')}</th>
                            <th className="px-4 py-2.5 text-right font-medium text-muted-foreground">{tc('download')}</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y">
                          {records.map((record) => {
                            const snapshot = exportKpisFromRecord(record);
                            return (
                            <tr key={record.id} className="hover:bg-muted/20">
                              <td className="px-4 py-3 text-muted-foreground">
                                <span className="flex items-center gap-1.5">
                                  <Clock size={12} />
                                  {dateTime(format, record.createdAt)}
                                </span>
                              </td>
                              <td className="px-4 py-3 font-medium">{record.graphLabel}</td>
                              <td className="px-4 py-3">{EXPORT_FORMAT_LABELS[record.format]}</td>
                              <td className="px-4 py-3 text-right font-mono text-muted-foreground">
                                {formatKpiCount(snapshot?.individuals)}
                              </td>
                              <td className="px-4 py-3 text-right font-mono text-muted-foreground">
                                {formatKpiCount(snapshot?.relations)}
                              </td>
                              <td className="px-4 py-3 text-right font-mono text-muted-foreground">
                                {formatKpiCount(snapshot?.properties)}
                              </td>
                              <td className="px-4 py-3">
                                <StatusBadge status={record.status} error={record.error} />
                              </td>
                              <td className="px-4 py-3 text-right">
                                {record.status === 'ready' && (
                                  <button
                                    type="button"
                                    onClick={() => void handleDownload(record)}
                                    disabled={downloadingId === record.id}
                                    className={cn(
                                      'inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-medium transition-colors hover:bg-muted',
                                      downloadingId === record.id && 'cursor-not-allowed opacity-50'
                                    )}
                                    title={t('downloadTitle', { graph: record.graphLabel, format: EXPORT_FORMAT_LABELS[record.format] })}
                                  >
                                    {downloadingId === record.id ? (
                                      <Loader2 size={12} className="animate-spin" />
                                    ) : (
                                      <Download size={12} />
                                    )}
                                    {tc('download')}
                                  </button>
                                )}
                              </td>
                            </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

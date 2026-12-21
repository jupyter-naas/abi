'use client';

/**
 * A created ontology's detail page actions (#1718): "Save to drive" writes
 * `<OntologyName>.ttl` at the root of the workspace drive (Files' rules: the caller puts
 * files there), "Download .ttl" downloads the same Turtle.
 */
import { useState } from 'react';
import { Download, HardDriveUpload, Loader2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, UserError, type MessageKey, type Text } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { toast } from '@/components/ui/toast';
import { getApiUrl } from '@/lib/config';
import { ontologyApiQuery } from '@/lib/ontology-query';
import { authFetch, LONG_READ_TIMEOUT_MS } from '@/stores/auth';

/** What the API said, as received; else the catalog's message with the status. */
async function failure(res: Response, fallback: MessageKey): Promise<Error> {
  const payload = await res.json().catch(() => ({}));
  return typeof payload?.detail === 'string' ? new Error(payload.detail) : new UserError(msg(fallback, { status: res.status }));
}

/** A failure's detail for a toast: the catalog's message, or what the API said. */
const detailOf = (error: unknown): Text | undefined =>
  error instanceof UserError ? error.text : error instanceof Error ? error.message : undefined;

/** The name a `Content-Disposition` gives, else `fallback`. */
export function attachmentName(header: string | null, fallback: string): string {
  if (!header) return fallback;
  const encoded = /filename\*=utf-8''([^;]+)/i.exec(header);
  if (encoded) return decodeURIComponent(encoded[1]);
  const plain = /filename="([^"]+)"/i.exec(header);
  return plain ? plain[1] : fallback;
}

/** Writes the workspace ontology Turtle to the workspace drive root (#1718). */
export async function saveOntologyToDrive(path: string): Promise<string> {
  const res = await authFetch(`${getApiUrl()}/api/ontology/ontologies/drive${ontologyApiQuery({ ontology_path: path })}`, { method: 'POST' });
  if (!res.ok) throw await failure(res, 'ontology.createdOntologyActions.driveFailedStatus');
  const saved = (await res.json()) as { name: string };
  return saved.name;
}

export function CreatedOntologyActions({ path, name }: { path: string; name: string }) {
  const t = useTranslations('ontology.createdOntologyActions');
  const [busy, setBusy] = useState<'drive' | 'download' | null>(null);
  const fallback = `${path.split('/').pop() || name}.ttl`;

  const saveToDrive = async () => {
    setBusy('drive');
    try {
      const fileName = await saveOntologyToDrive(path);
      toast.success(msg('ontology.createdOntologyActions.savedToDrive'), fileName);
    } catch (error) {
      toast.error(msg('ontology.createdOntologyActions.driveFailed'), detailOf(error));
    } finally {
      setBusy(null);
    }
  };

  const download = async () => {
    setBusy('download');
    try {
      // An export: a long read, under its own bound (#2065).
      const res = await authFetch(`${getApiUrl()}/api/ontology/export${ontologyApiQuery({ ontology_path: path })}`, {}, { timeoutMs: LONG_READ_TIMEOUT_MS });
      if (!res.ok) throw await failure(res, 'ontology.createdOntologyActions.downloadFailedStatus');
      const url = URL.createObjectURL(await res.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = attachmentName(res.headers.get('content-disposition'), fallback);
      link.click();
      URL.revokeObjectURL(url);
    } catch (error) {
      toast.error(msg('ontology.createdOntologyActions.downloadFailed'), detailOf(error));
    } finally {
      setBusy(null);
    }
  };

  return (
    <>
      <Button size="sm" variant="secondary" onClick={() => void saveToDrive()} disabled={busy !== null}>
        {busy === 'drive' ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : <HardDriveUpload size={14} aria-hidden="true" />}
        {t('saveToDrive')}
      </Button>
      <Button size="sm" variant="secondary" onClick={() => void download()} disabled={busy !== null}>
        {busy === 'download' ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : <Download size={14} aria-hidden="true" />}
        {t('download')}
      </Button>
    </>
  );
}

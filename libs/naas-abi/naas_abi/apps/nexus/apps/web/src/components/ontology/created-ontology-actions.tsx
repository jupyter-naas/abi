'use client';

/**
 * A created ontology's detail page actions (#1718): "Save to drive" writes
 * `<OntologyName>.ttl` at the root of the workspace drive (Files' rules: the caller puts
 * files there), "Download .ttl" downloads the same Turtle.
 */
import { useState } from 'react';
import { Download, HardDriveUpload, Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { toast } from '@/components/ui/toast';
import { getApiUrl } from '@/lib/config';
import { ontologyApiQuery } from '@/lib/ontology-query';
import { authFetch, LONG_READ_TIMEOUT_MS } from '@/stores/auth';

async function failure(res: Response, fallback: string): Promise<Error> {
  const payload = await res.json().catch(() => ({}));
  return new Error(typeof payload?.detail === 'string' ? payload.detail : `${fallback} (${res.status})`);
}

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
  if (!res.ok) throw await failure(res, 'Could not save to the drive');
  const saved = (await res.json()) as { name: string };
  return saved.name;
}

export function CreatedOntologyActions({ path, name }: { path: string; name: string }) {
  const [busy, setBusy] = useState<'drive' | 'download' | null>(null);
  const fallback = `${path.split('/').pop() || name}.ttl`;

  const saveToDrive = async () => {
    setBusy('drive');
    try {
      const fileName = await saveOntologyToDrive(path);
      toast.success('Saved to drive', fileName);
    } catch (error) {
      toast.error('Could not save to the drive', error instanceof Error ? error.message : undefined);
    } finally {
      setBusy(null);
    }
  };

  const download = async () => {
    setBusy('download');
    try {
      // An export: a long read, under its own bound (#2065).
      const res = await authFetch(`${getApiUrl()}/api/ontology/export${ontologyApiQuery({ ontology_path: path })}`, {}, { timeoutMs: LONG_READ_TIMEOUT_MS });
      if (!res.ok) throw await failure(res, 'Could not download the ontology');
      const url = URL.createObjectURL(await res.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = attachmentName(res.headers.get('content-disposition'), fallback);
      link.click();
      URL.revokeObjectURL(url);
    } catch (error) {
      toast.error('Could not download the ontology', error instanceof Error ? error.message : undefined);
    } finally {
      setBusy(null);
    }
  };

  return (
    <>
      <Button size="sm" variant="secondary" onClick={() => void saveToDrive()} disabled={busy !== null}>
        {busy === 'drive' ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : <HardDriveUpload size={14} aria-hidden="true" />}
        Save to drive
      </Button>
      <Button size="sm" variant="secondary" onClick={() => void download()} disabled={busy !== null}>
        {busy === 'download' ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : <Download size={14} aria-hidden="true" />}
        Download .ttl
      </Button>
    </>
  );
}

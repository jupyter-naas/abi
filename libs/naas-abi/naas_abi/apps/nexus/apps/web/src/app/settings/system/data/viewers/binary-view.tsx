'use client';

/** Binary values: images shown, anything else as a hex dump on demand. */
import { useEffect, useState } from 'react';
import { Binary, FileQuestion } from 'lucide-react';
import { imageUrlFor, releaseImageUrl } from '@/lib/image-object-url';
import { formatBytes, isImage } from '../data-model';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';

const HEX_BYTES = 4096;
const IMAGE_LIMIT = 15 * 1024 * 1024;

export function hexDump(bytes: Uint8Array): string[] {
  const lines: string[] = [];
  for (let offset = 0; offset < bytes.length; offset += 16) {
    const chunk = bytes.slice(offset, offset + 16);
    const hex = Array.from(chunk, (b) => b.toString(16).padStart(2, '0')).join(' ');
    const ascii = Array.from(chunk, (b) => (b >= 32 && b < 127 ? String.fromCharCode(b) : '·')).join('');
    lines.push(`${offset.toString(16).padStart(8, '0')}  ${hex.padEnd(47, ' ')}  ${ascii}`);
  }
  return lines;
}

function ImagePreview({ name, load }: { name: string; load: () => Promise<Blob | null> }) {
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let revoked: string | null = null;
    let cancelled = false;
    void load().then(async (blob) => {
      if (cancelled) return;
      if (!blob) return setFailed(true);
      // An SVG of the store is shown from a data: URI, never an object URL of this origin.
      const shown = await imageUrlFor(blob);
      if (cancelled) return releaseImageUrl(shown);
      revoked = shown;
      setUrl(shown);
    });
    return () => {
      cancelled = true;
      releaseImageUrl(revoked);
    };
  }, [load]);
  if (failed) return <EmptyState icon={<FileQuestion size={22} strokeWidth={1.5} />} title="Preview unavailable" />;
  if (!url) return <div className="binary-image-loading" aria-busy="true" />;
  return (
    <figure className="binary-image">
      {/* eslint-disable-next-line @next/next/no-img-element -- a blob or data URL, not an optimizable asset */}
      <img src={url} alt={name} />
    </figure>
  );
}

export function BinaryView({
  name,
  mediaType,
  size,
  load,
}: {
  name: string;
  mediaType?: string;
  size: number | null;
  load?: () => Promise<Blob | null>;
}) {
  const [lines, setLines] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);
  if (load && isImage(name, mediaType) && (size ?? 0) <= IMAGE_LIMIT) {
    return <ImagePreview name={name} load={load} />;
  }
  return (
    <div className="binary">
      <EmptyState icon={<Binary size={22} strokeWidth={1.5} />} title="Binary content" description={[formatBytes(size), mediaType].filter(Boolean).join(' · ') || 'Not text'} />
      {load && !lines && (
        <div className="binary-actions">
          <Button
            variant="secondary"
            size="sm"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              const blob = await load();
              setBusy(false);
              if (blob) setLines(hexDump(new Uint8Array(await blob.slice(0, HEX_BYTES).arrayBuffer())));
            }}
          >
            {busy ? 'Loading…' : 'Show hex dump'}
          </Button>
        </div>
      )}
      {lines && (
        <>
          <pre className="binary-hex">{lines.join('\n')}</pre>
          {(size ?? 0) > HEX_BYTES && <p className="data-muted">First {formatBytes(HEX_BYTES)} shown.</p>}
        </>
      )}
    </div>
  );
}

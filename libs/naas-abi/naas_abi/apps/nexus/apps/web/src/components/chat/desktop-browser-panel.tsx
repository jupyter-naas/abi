'use client';

import { useEffect, useRef, useState } from 'react';
import { ArrowLeft, RotateCw } from 'lucide-react';

export function DesktopBrowserPanel({ bridge, dragging, active }: {
  bridge: AbiDesktopBridge;
  dragging: boolean;
  active?: AbiBrowserState["tabs"][number];
}) {
  const page = useRef<HTMLDivElement>(null);
  const [address, setAddress] = useState('');
  const [error, setError] = useState(false);

  useEffect(() => {
    const target = page.current;
    if (!target || dragging) return;
    let mounted = true;
    const resize = () => {
      const rect = target.getBoundingClientRect();
      void bridge.browserCommand('bounds', {
        x: Math.max(0, Math.round(rect.left)),
        y: Math.max(0, Math.round(rect.top)),
        width: Math.round(rect.width),
        height: Math.round(rect.height),
      }).catch(() => { if (mounted) setError(true); });
    };
    const observer = new ResizeObserver(resize);
    observer.observe(target);
    window.addEventListener('resize', resize);
    resize();
    return () => {
      mounted = false;
      observer.disconnect();
      window.removeEventListener('resize', resize);
      void bridge.browserCommand('bounds', null).catch(() => {});
    };
  }, [bridge, dragging]);

  useEffect(() => { setAddress(active?.url ?? ''); }, [active?.id, active?.url]);

  async function command(name: string, value?: string | number) {
    setError(false);
    try {
      await bridge.browserCommand(name, value);
    } catch {
      setError(true);
    }
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-background" role="region" aria-label="Browser">
      <form className="flex items-center gap-1 border-b border-border p-2" onSubmit={(event) => {
        event.preventDefault();
        const value = address.trim();
        if (value) void command('navigate', /^[a-z][a-z\d+.-]*:/i.test(value) ? value : `https://${value}`);
      }}>
        <button type="button" className="rounded-md p-1.5 hover:bg-muted" aria-label="Retour" onClick={() => void command('back')}><ArrowLeft size={16} /></button>
        <button type="button" className="rounded-md p-1.5 hover:bg-muted" aria-label="Actualiser" onClick={() => void command('reload')}><RotateCw size={15} /></button>
        <input aria-label="Adresse web" className="min-w-0 flex-1 rounded-md border border-border bg-muted/40 px-2 py-1.5 text-sm" placeholder="docs.naas.ai" value={address} onChange={(event) => setAddress(event.target.value)} />
        <button type="submit" className="rounded-md border border-border px-2 py-1.5 text-xs hover:bg-muted">Ouvrir</button>
      </form>
      {error && <p role="alert" className="px-3 py-2 text-xs text-destructive">Impossible de charger cette page.</p>}
      <div ref={page} className="min-h-0 flex-1 bg-muted/20" />
    </div>
  );
}

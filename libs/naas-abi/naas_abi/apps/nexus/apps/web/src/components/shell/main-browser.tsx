'use client';

import { useEffect, useState } from 'react';
import { Plus, X } from 'lucide-react';
import { DesktopBrowserPanel } from '@/components/chat/desktop-browser-panel';
import { useWorkspaceStore } from '@/stores/workspace';
import { openBrowserTab } from './pane-features';

export function MainBrowser() {
  const bridge = window.abiDesktop?.mainBrowser;
  const close = useWorkspaceStore((state) => state.setBrowserInMain);
  const [state, setState] = useState<AbiBrowserState>({ tabs: [] });
  const [error, setError] = useState(false);

  useEffect(() => {
    if (!bridge) return;
    let live = true;
    const stop = bridge.onBrowserState(setState);
    void bridge.browserCommand('state').then((state) => {
      if (live && state) setState(state);
    }).catch(() => { if (live) setError(true); });
    return () => { live = false; stop(); };
  }, [bridge]);

  if (!bridge) return null;
  const active = state.tabs.find((tab) => tab.id === state.activeTab);
  const handleError = () => setError(true);

  return (
    <div className="absolute inset-0 flex flex-col">
      <div className="flex items-center border-b border-border" aria-label="Browser tabs">
        <div className="flex min-w-0 flex-1 overflow-x-auto">
          {state.tabs.map((tab) => (
            <div key={tab.id} className="flex max-w-48 shrink-0 items-center border-r border-border">
              <button type="button" aria-pressed={tab.id === active?.id}
                className="truncate px-3 py-2 text-sm aria-pressed:bg-muted"
                onClick={() => void bridge.browserCommand('select', tab.id).catch(handleError)}>
                {tab.title}
              </button>
              <button type="button" className="p-2" aria-label={`Close ${tab.title}`}
                onClick={() => void bridge.browserCommand('close', tab.id).catch(handleError)}>
                <X size={14} />
              </button>
            </div>
          ))}
        </div>
        <button type="button" className="p-2" aria-label="New browser tab" onClick={() => void openBrowserTab(bridge).catch(handleError)}>
          <Plus size={16} />
        </button>
        <button type="button" className="p-2" aria-label="Close Browser" onClick={() => close(false)}>
          <X size={16} />
        </button>
      </div>
      {error && <p role="alert" className="px-3 py-2 text-sm text-destructive">Could not update browser tabs.</p>}
      <DesktopBrowserPanel bridge={bridge} dragging={false} active={active} />
    </div>
  );
}

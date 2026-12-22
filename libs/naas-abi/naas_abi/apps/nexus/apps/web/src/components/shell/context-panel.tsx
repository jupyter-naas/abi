'use client';

import { useState, useEffect } from 'react';
import { X, FileText, Network, Clock } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { useWorkspaceStore } from '@/stores/workspace';

export function ContextPanel() {
  const t = useTranslations('shell.contextPanel');
  const tc = useTranslations('common');
  const [mounted, setMounted] = useState(false);
  const contextPanelOpen = useWorkspaceStore((s) => s.contextPanelOpen);
  const toggleContextPanel = useWorkspaceStore((s) => s.toggleContextPanel);

  useEffect(() => {
    setMounted(true);
  }, []);

  // On server render as closed to prevent hydration mismatch
  if (!mounted || !contextPanelOpen) return null;

  return (
    <aside className="glass flex h-full w-80 flex-col border-l border-border/50">
      {/* Header */}
      <div className="flex h-14 items-center justify-between border-b px-4">
        <h2 className="font-semibold">{t('title')}</h2>
        <button
          onClick={toggleContextPanel}
          aria-label={tc('close')}
          className={cn(
            'flex h-8 w-8 items-center justify-center rounded-lg text-muted-foreground transition-colors',
            'hover:bg-accent hover:text-accent-foreground'
          )}
        >
          <X size={16} />
        </button>
      </div>

      {/* Content */}
      <div className="flex-1 overflow-auto p-4">
        {/* Active context */}
        <div className="mb-6">
          <h3 className="mb-3 text-sm font-medium text-muted-foreground">{t('activeContext')}</h3>
          <div className="space-y-2">
            <div className="flex items-center gap-3 rounded-lg border p-3 text-sm">
              <FileText size={16} className="text-muted-foreground" />
              <span>{t('noFiles')}</span>
            </div>
          </div>
        </div>

        {/* Related entities */}
        <div className="mb-6">
          <h3 className="mb-3 text-sm font-medium text-muted-foreground">{t('relatedEntities')}</h3>
          <div className="space-y-2">
            <div className="flex items-center gap-3 rounded-lg border p-3 text-sm">
              <Network size={16} className="text-muted-foreground" />
              <span>{t('noEntities')}</span>
            </div>
          </div>
        </div>

        {/* Recent activity */}
        <div>
          <h3 className="mb-3 text-sm font-medium text-muted-foreground">{t('recentActivity')}</h3>
          <div className="space-y-2">
            <div className="flex items-center gap-3 rounded-lg border p-3 text-sm">
              <Clock size={16} className="text-muted-foreground" />
              <span>{t('noActivity')}</span>
            </div>
          </div>
        </div>
      </div>
    </aside>
  );
}

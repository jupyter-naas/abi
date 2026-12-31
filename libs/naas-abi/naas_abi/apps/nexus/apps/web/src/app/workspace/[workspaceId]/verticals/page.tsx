'use client';

import { useState } from 'react';
import { useParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { useNavText } from '@/components/shell/nav-registry';
import Link from 'next/link';
import { Boxes, Code, GitPullRequest } from 'lucide-react';
import { getVertical, VERTICALS } from '@/lib/verticals';
import { AgentPanel } from '@/components/verticals/agent-panel';
import { cn } from '@/lib/utils';
import { useFeature } from '@/hooks/use-feature';

export default function VerticalsPage() {
  const t = useTranslations('verticals');
  const nav = useNavText();
  const sessionsOffered = useFeature('agent_session');
  const params = useParams();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const [activeId, setActiveId] = useState<string | null>(VERTICALS[0]?.id ?? null);
  const active = activeId ? getVertical(activeId) : null;
  const wsBase = `/workspace/${workspaceId}`;

  return (
    <div className="flex h-full flex-col">
      <header className="flex h-14 flex-shrink-0 items-center gap-3 border-b border-border/50 px-4">
        <Boxes size={18} className="text-workspace-accent" />
        <h1 className="text-sm font-medium">{nav.label('verticals')}</h1>
        <span className="text-xs text-muted-foreground">{t('subtitle')}</span>
      </header>

      <div className="flex flex-1 overflow-hidden">
        <aside className="w-72 flex-shrink-0 overflow-y-auto border-e border-border/50">
          {VERTICALS.map((v) => (
            <button
              key={v.id}
              onClick={() => setActiveId(v.id)}
              className={cn(
                'flex w-full flex-col gap-1 border-b border-border/30 px-3 py-3 text-start transition-colors hover:bg-workspace-accent-5',
                activeId === v.id && 'bg-workspace-accent-10',
              )}
            >
              <span className="text-sm font-medium">{t(`items.${v.id}.title`)}</span>
              <span className="line-clamp-2 text-xs text-muted-foreground">{t(`items.${v.id}.description`)}</span>
            </button>
          ))}
        </aside>

        <main className="flex-1 overflow-hidden">
          {!active ? (
            <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
              {t('select')}
            </div>
          ) : (
            <div className="flex h-full">
              <div className="flex-1 space-y-4 overflow-y-auto p-5">
                <div>
                  <h2 className="text-base font-medium">{t(`items.${active.id}.title`)}</h2>
                  <p className="mt-1 text-sm text-muted-foreground">{t(`items.${active.id}.description`)}</p>
                  <p className="mt-2 text-xs text-muted-foreground">
                    {t.rich('module', {
                      module: active.module,
                      code: (chunks) => <code className="rounded bg-muted px-1 py-0.5">{chunks}</code>,
                    })}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  {sessionsOffered && (
                    <Link
                      href={`${wsBase}/agent-sessions`}
                      className="flex items-center gap-1.5 rounded-md border border-border px-3 py-1.5 text-xs font-medium hover:bg-workspace-accent-10"
                    >
                      <Code size={14} />
                      {t('agentSessions')}
                    </Link>
                  )}
                  <Link
                    href={`${wsBase}/code/pulls`}
                    className="flex items-center gap-1.5 rounded-md border border-border px-3 py-1.5 text-xs font-medium hover:bg-workspace-accent-10"
                  >
                    <GitPullRequest size={14} />
                    {t('review')}
                  </Link>
                </div>
                <p className="text-xs text-muted-foreground">{t('about')}</p>
              </div>
              <div className="w-96 flex-shrink-0 border-s border-border/50">
                <AgentPanel agent={active.agent} />
              </div>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}

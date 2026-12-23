'use client';

import './coding-environment.css';

import { Bot, LayoutTemplate, Monitor, TerminalSquare } from 'lucide-react';
import type { ResourceDetail, ResourceEntry } from '../data-types';
import { Badge } from '@/components/ui/badge';
import { Avatar, RelativeTime, StatusPill } from '../data-ui';
import { StatusView, phaseTone } from '../viewers/status-view';
import { useTranslations } from 'next-intl';
import { msg } from '@/i18n/message';
import { dm, navLabel, noun } from '../data-text';
import type { ServiceView } from './types';

const ENVIRONMENTS = 'environments';

function isTemplate(entry: ResourceEntry): boolean {
  return entry.id.startsWith('templates/');
}

function AgentReadiness({ ready }: { ready: boolean }) {
  const t = useTranslations('settings.platform.system.data.services.codingEnvironment');
  return (
    <Badge variant={ready ? 'success' : 'neutral'}>
      <Bot size={11} aria-hidden="true" /> {ready ? t('agentReady') : t('agentNotReady')}
    </Badge>
  );
}

function Owner({ name }: { name: string | undefined }) {
  const t = useTranslations('settings.platform.system.data.services.codingEnvironment');
  if (!name) return <span className="data-muted">{t('noOwner')}</span>;
  return (
    <span className="data-codenv-owner">
      <Avatar name={name} />
      <span className="data-codenv-owner-name" title={name}>
        {name}
      </span>
    </span>
  );
}

function ReadOnlyBadge() {
  const t = useTranslations('settings.platform.system.data.browser');
  return <Badge>{t('readOnly')}</Badge>;
}

function RootCard({ entry }: { entry: ResourceEntry }) {
  const count = entry.attributes.count;
  return (
    <div className="data-codenv-root">
      {count !== undefined && <p className="data-codenv-count">{count}</p>}
      <p dir="auto" className="data-card-summary own-direction">{entry.attributes.summary}</p>
    </div>
  );
}

function EnvironmentCard({ entry }: { entry: ResourceEntry }) {
  const a = entry.attributes;
  return (
    <div className="data-codenv-card">
      <span className="data-codenv-status">
        <AgentReadiness ready={a.ready === 'yes'} />
      </span>
      <Owner name={a.owner} />
    </div>
  );
}

function EnvironmentPreview({ detail }: { detail: ResourceDetail }) {
  const t = useTranslations('settings.platform.system.data.services.codingEnvironment');
  const tc = useTranslations('common');
  const view = (detail.view ?? {}) as { phase?: string; fields?: Record<string, unknown>; created_at?: string | null };
  const a = detail.entry.attributes;
  if (isTemplate(detail.entry)) return <StatusView fields={view.fields} />;
  return (
    <div className="data-codenv-preview">
      <div className="data-codenv-hero">
        <AgentReadiness ready={a.ready === 'yes'} />
        {view.created_at && (
          <span className="data-muted">
            {t.rich('createdAt', { time: () => <RelativeTime iso={view.created_at} /> })}
          </span>
        )}
      </div>
      <div className="data-codenv-owner-block">
        <span className="data-section-title">{tc('owner')}</span>
        <Owner name={a.owner} />
      </div>
      <StatusView fields={view.fields} />
    </div>
  );
}

export const codingEnvironmentView: ServiceView = {
  name: 'coding_environment',
  label: navLabel('codingEnvironments'),
  description: dm('services.codingEnvironment.description'),
  icon: TerminalSquare,
  noun: noun('environment'),
  entryIcon: (entry) => {
    if (entry.kind === 'container') return entry.id === ENVIRONMENTS ? Monitor : LayoutTemplate;
    return isTemplate(entry) ? LayoutTemplate : Monitor;
  },
  nounFor: (entry) => {
    if (entry.kind === 'container') return noun('group');
    return isTemplate(entry) ? noun('template') : noun('environment');
  },
  level: (depth, parent) => {
    if (depth === 0) {
      return {
        noun: noun('group'),
        layout: 'cards',
        card: (entry) => <RootCard entry={entry} />,
      };
    }
    if (parent === ENVIRONMENTS) {
      return {
        noun: noun('environment'),
        layout: 'cards',
        card: (entry) => <EnvironmentCard entry={entry} />,
        columns: [
          {
            id: 'template',
            label: dm('services.codingEnvironment.template'),
            width: '1fr',
            render: (e) => <span className="data-mono">{e.attributes.template || '—'}</span>,
          },
          { id: 'created', label: msg('common.created'), width: '1fr', render: (e) => <RelativeTime iso={e.modified} /> },
        ],
        emptyTitle: dm('services.codingEnvironment.environmentsEmptyTitle'),
        emptyText: dm('services.codingEnvironment.environmentsEmptyText'),
      };
    }
    return {
      noun: noun('template'),
      columns: [
        {
          id: 'version',
          label: dm('services.codingEnvironment.activeVersion'),
          width: 'minmax(140px, 0.5fr)',
          render: (e) => <span className="data-mono">{e.attributes.active_version}</span>,
        },
      ],
      emptyTitle: dm('services.codingEnvironment.templatesEmptyTitle'),
      emptyText: dm('services.codingEnvironment.templatesEmptyText'),
    };
  },
  summary: (entry) => (isTemplate(entry) ? undefined : entry.attributes.summary),
  badges: (entry) =>
    entry.kind === 'item' && !isTemplate(entry) ? (
      <StatusPill
        tone={phaseTone(entry.attributes.phase)}
        label={entry.attributes.phase ?? msg('common.unknown')}
        pulse={phaseTone(entry.attributes.phase) === 'info'}
      />
    ) : isTemplate(entry) ? (
      <ReadOnlyBadge />
    ) : null,
  facts: (detail) =>
    isTemplate(detail.entry)
      ? [
          {
            label: dm('services.codingEnvironment.activeVersion'),
            value: <span className="data-mono">{detail.entry.attributes.active_version}</span>,
          },
        ]
      : [
          { label: dm('services.codingEnvironment.template'), value: detail.entry.attributes.template || '—' },
          { label: msg('common.created'), value: <RelativeTime iso={detail.entry.modified} /> },
        ],
  preview: (detail) => (detail.view?.type === 'status' ? <EnvironmentPreview detail={detail} /> : null),
  deleteWarning: () => dm('services.codingEnvironment.deleteWarning'),
};

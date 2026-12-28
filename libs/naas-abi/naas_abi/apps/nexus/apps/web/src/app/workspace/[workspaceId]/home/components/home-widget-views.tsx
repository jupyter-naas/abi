'use client';

import { useEffect, useState, type ReactNode } from 'react';
import { ExternalLink, File, Folder, MessageSquare } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import type { AppItem } from '@/stores/apps';
import { UNTITLED_CONVERSATION_TITLE } from '@/stores/workspace';
import type { StarredItem } from '@/stores/files';
import { linkLabel, widgetRows, type HomeWidget, type HomeWidgetSize } from '@/lib/home-widgets';

/** What the widgets read, loaded by the Home page (no fetch of their own). */
export interface HomeWidgetData {
  conversations: { id: string; title: string; updatedAt: Date }[];
  starred: StarredItem[];
  apps: AppItem[];
  /** False in edit mode: a click selects nothing and opens nothing. */
  interactive: boolean;
  onOpenConversation: (id: string) => void;
  onOpenStarred: (item: StarredItem) => void;
  onOpenApp: (appId: string) => void;
}

const rowClass =
  'flex w-full min-w-0 items-center gap-2 px-1 py-1 text-start text-[13px] text-white/90 hover:bg-white/10 disabled:hover:bg-transparent';

function Title({ children }: { children: ReactNode }) {
  return <div className="mb-1.5 truncate text-[11px] font-semibold uppercase tracking-wide text-white/80">{children}</div>;
}

function Empty({ children }: { children: ReactNode }) {
  return <p className="text-[13px] text-white/75">{children}</p>;
}

function useNow(): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 15_000);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

function ClockWidget({ size }: { size: HomeWidgetSize }) {
  const now = useNow();
  const format = useFormatter();
  const time = format.dateTime(now, { hour: '2-digit', minute: '2-digit' });
  const date = format.dateTime(now, {
    weekday: 'long',
    day: 'numeric',
    month: size === 'small' ? 'short' : 'long',
    ...(size === 'small' ? {} : { year: 'numeric' }),
  });
  return (
    <div className="flex h-full flex-col justify-center">
      <div
        className={
          size === 'large'
            ? 'text-6xl font-light tabular-nums'
            : size === 'medium'
              ? 'text-5xl font-light tabular-nums'
              : 'whitespace-nowrap text-3xl font-light tabular-nums sm:text-4xl'
        }
        suppressHydrationWarning
      >
        {time}
      </div>
      <div className="mt-1 text-[13px] capitalize text-white/75" suppressHydrationWarning>
        {date}
      </div>
    </div>
  );
}

function NoteWidget({ widget }: { widget: HomeWidget }) {
  const t = useTranslations('home.widgets');
  const text = widget.config.text?.trim();
  return (
    <div className="flex h-full min-h-0 flex-col">
      {widget.config.title && <Title>{widget.config.title}</Title>}
      {text ? (
        <p className="min-h-0 flex-1 overflow-hidden whitespace-pre-wrap break-words text-[13px] leading-snug">{text}</p>
      ) : (
        <Empty>{t('emptyNote')}</Empty>
      )}
    </div>
  );
}

function LinksWidget({ widget, data }: { widget: HomeWidget; data: HomeWidgetData }) {
  const t = useTranslations('home.widgets');
  const links = (widget.config.links ?? []).slice(0, widgetRows(widget.size));
  return (
    <div className="flex h-full min-h-0 flex-col">
      <Title>{widget.config.title || t('kinds.links.label')}</Title>
      {links.length === 0 ? (
        <Empty>{t('noLinks')}</Empty>
      ) : (
        <ul className="min-h-0 space-y-0.5 overflow-hidden">
          {links.map((link, index) => (
            <li key={`${link.url}-${index}`}>
              <a
                href={data.interactive ? link.url : undefined}
                target="_blank"
                rel="noopener noreferrer"
                className={rowClass}
                title={link.url}
              >
                <ExternalLink size={13} className="shrink-0 text-white/75" />
                <span className="truncate">{linkLabel(link)}</span>
              </a>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ConversationsWidget({ widget, data }: { widget: HomeWidget; data: HomeWidgetData }) {
  const t = useTranslations('home.widgets');
  const tl = useTranslations('chat.list');
  const rows = data.conversations.slice(0, widgetRows(widget.size));
  return (
    <div className="flex h-full min-h-0 flex-col">
      <Title>{widget.config.title || t('kinds.conversations.label')}</Title>
      {rows.length === 0 ? (
        <Empty>{t('noConversations')}</Empty>
      ) : (
        <ul className="min-h-0 space-y-0.5 overflow-hidden">
          {rows.map((conversation) => (
            <li key={conversation.id}>
              <button
                type="button"
                className={rowClass}
                disabled={!data.interactive}
                onClick={() => data.onOpenConversation(conversation.id)}
              >
                <MessageSquare size={13} className="shrink-0 text-white/75" />
                <span dir="auto" className="truncate own-direction">
                  {!conversation.title || conversation.title === UNTITLED_CONVERSATION_TITLE ? tl('untitled') : conversation.title}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function StarredWidget({ widget, data }: { widget: HomeWidget; data: HomeWidgetData }) {
  const t = useTranslations('home.widgets');
  const rows = data.starred.slice(0, widgetRows(widget.size));
  return (
    <div className="flex h-full min-h-0 flex-col">
      <Title>{widget.config.title || t('kinds.starred.label')}</Title>
      {rows.length === 0 ? (
        <Empty>{t('noStarred')}</Empty>
      ) : (
        <ul className="min-h-0 space-y-0.5 overflow-hidden">
          {rows.map((item) => (
            <li key={`${item.source}:${item.path}`}>
              <button
                type="button"
                className={rowClass}
                disabled={!data.interactive}
                onClick={() => data.onOpenStarred(item)}
                title={item.path}
              >
                {item.type === 'folder' ? (
                  <Folder size={13} className="shrink-0 text-white/75" />
                ) : (
                  <File size={13} className="shrink-0 text-white/75" />
                )}
                <span dir="auto" className="truncate own-direction">{item.name}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function AppsWidget({ widget, data }: { widget: HomeWidget; data: HomeWidgetData }) {
  const t = useTranslations('home.widgets');
  const tc = useTranslations('common');
  const limit = widget.size === 'large' ? 16 : widget.size === 'medium' ? 8 : 4;
  const apps = data.apps.slice(0, limit);
  const columns = widget.size === 'small' ? 'grid-cols-2' : 'grid-cols-4';
  return (
    <div className="flex h-full min-h-0 flex-col">
      <Title>{widget.config.title || tc('apps')}</Title>
      {apps.length === 0 ? (
        <Empty>{t('noApps')}</Empty>
      ) : (
        <div className={`grid ${columns} gap-2`}>
          {apps.map((app) => (
            <button
              key={app.app_id}
              type="button"
              disabled={!data.interactive}
              onClick={() => data.onOpenApp(app.app_id)}
              title={app.name}
              className="flex min-w-0 flex-col items-center gap-1"
            >
              {app.avatar_url ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img src={app.avatar_url} alt="" className="h-9 w-9 object-cover" />
              ) : (
                <span className="flex h-9 w-9 items-center justify-center bg-white/15 text-lg">
                  {app.icon_emoji || app.name.slice(0, 1)}
                </span>
              )}
              {widget.size !== 'small' && <span dir="auto" className="w-full truncate text-center text-[11px]">{app.name}</span>}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/** The content of one widget, inside its card. */
export function HomeWidgetView({ widget, data }: { widget: HomeWidget; data: HomeWidgetData }) {
  switch (widget.type) {
    case 'clock':
      return <ClockWidget size={widget.size} />;
    case 'note':
      return <NoteWidget widget={widget} />;
    case 'links':
      return <LinksWidget widget={widget} data={data} />;
    case 'conversations':
      return <ConversationsWidget widget={widget} data={data} />;
    case 'starred':
      return <StarredWidget widget={widget} data={data} />;
    case 'apps':
      return <AppsWidget widget={widget} data={data} />;
    default:
      return null;
  }
}

'use client';

/**
 * A LangGraph checkpoint: a thread's state after one step. The conversation as a
 * transcript (tool calls, results, models, tokens), the other state, the step's
 * pending writes and its metadata. Decoded by the API without importing anything.
 */
import { useState } from 'react';
import {
  ArrowLeft,
  Bot,
  ChevronDown,
  ChevronRight,
  Inbox,
  MessageSquare,
  Settings2,
  User,
  Wrench,
  type LucideIcon,
} from 'lucide-react';
import { useTranslations } from 'next-intl';
import { absoluteTime, formatCount } from '../data-model';
import type { CheckpointMessage, CheckpointView as Checkpoint, CheckpointWrite } from '../data-types';
import { Badge } from '@/components/ui/badge';
import { EmptyState } from '@/components/ui/empty-state';
import { Tabs } from '@/components/ui/tabs';
import { RelativeTime, type Tone } from '../data-ui';
import { CopyButton } from '@/components/ui/copy-button';
import { JsonTree } from './json-tree';

const ROLE_ICONS: Record<string, LucideIcon> = { human: User, ai: Bot, tool: Wrench, system: Settings2 };

const SOURCE_TONES: Record<string, Tone> = { input: 'info', loop: 'neutral', update: 'warning', fork: 'warning' };

// Characters shown before "Show all"; system prompts are folded shorter.
const CLAMP = 700;
const CLAMP_SYSTEM = 220;

export function brief(value: unknown, limit = 90): string {
  const text = typeof value === 'string' ? value : JSON.stringify(value) ?? '';
  return text.length <= limit ? text : `${text.slice(0, limit - 1)}…`;
}

function Text({ text, clamp }: { text: string; clamp: number }) {
  const t = useTranslations('settings.platform.system.data.viewers.checkpoint');
  const tc = useTranslations('common');
  const [open, setOpen] = useState(false);
  if (!text) return null;
  const long = text.length > clamp;
  return (
    <div className="ckpt-text">
      <p className="ckpt-text-body">{open || !long ? text : `${text.slice(0, clamp)}…`}</p>
      {long && (
        <button type="button" className="data-text-button" onClick={() => setOpen(!open)}>
          {open ? tc('showLess') : t('showAll', { count: text.length })}
        </button>
      )}
    </div>
  );
}

function ToolCall({ call }: { call: NonNullable<CheckpointMessage['tool_calls']>[number] }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="ckpt-call">
      <button type="button" className="ckpt-call-head" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? <ChevronDown size={12} aria-hidden="true" /> : <ChevronRight size={12} aria-hidden="true" />}
        <Wrench size={12} aria-hidden="true" />
        <span className="ckpt-call-name">{call.name ?? <ToolWord />}</span>
        <span className="ckpt-call-args data-mono">{brief(call.args)}</span>
      </button>
      {open && (
        <div className="ckpt-call-body">
          {call.id && <p className="ckpt-note data-mono">{call.id}</p>}
          <JsonTree value={call.args} toolbar={false} />
        </div>
      )}
    </div>
  );
}

function ToolWord() {
  const t = useTranslations('settings.platform.system.data.viewers.checkpoint');
  return <>{t('tool')}</>;
}

function Message({ message }: { message: CheckpointMessage }) {
  const t = useTranslations('settings.platform.system.data.viewers.checkpoint');
  const known = Object.hasOwn(ROLE_ICONS, message.role);
  const Icon = known ? ROLE_ICONS[message.role] : MessageSquare;
  const usage = message.usage;
  return (
    <li className={`ckpt-message ckpt-message-${message.role}`}>
      <div className="ckpt-message-head">
        <Icon size={13} aria-hidden="true" />
        <span className="ckpt-message-role">
          {message.role === 'tool' && message.name
            ? t('toolNamed', { name: message.name })
            : known
              ? t('role', { role: message.role })
              : message.role}
        </span>
        {message.model && <Badge mono>{message.model}</Badge>}
        {message.status === 'error' && <Badge variant="destructive">{t('error')}</Badge>}
        <span className="data-spacer" />
        {usage && (usage.input_tokens !== undefined || usage.output_tokens !== undefined) && (
          <span className="ckpt-usage" title={t('tokensTitle')}>
            {t('tokens', { input: usage.input_tokens ?? 0, output: usage.output_tokens ?? 0 })}
          </span>
        )}
      </div>
      <Text text={message.content} clamp={message.role === 'system' ? CLAMP_SYSTEM : CLAMP} />
      {message.truncated !== undefined && (
        <p className="ckpt-note">{t('cut', { limit: 20_000, count: message.truncated })}</p>
      )}
      {message.tool_calls?.map((call, i) => <ToolCall key={call.id ?? i} call={call} />)}
    </li>
  );
}

function isMessage(value: unknown): value is CheckpointMessage {
  return !!value && typeof value === 'object' && 'role' in value && 'content' in value;
}

function Write({ write }: { write: CheckpointWrite }) {
  const t = useTranslations('settings.platform.system.data.viewers.checkpoint');
  const value = write.value;
  const messages = Array.isArray(value) && value.every(isMessage) ? (value as CheckpointMessage[]) : isMessage(value) ? [value] : null;
  return (
    <li className="ckpt-write">
      <div className="ckpt-write-head">
        <Badge mono>{write.channel ?? '—'}</Badge>
        <span className="ckpt-write-task data-mono" title={write.task_id ?? undefined}>
          {write.task_path || write.task_id}
        </span>
      </div>
      {messages ? (
        <ol className="ckpt-messages ckpt-messages-nested">
          {messages.map((m, i) => (
            <Message key={m.id ?? i} message={m} />
          ))}
        </ol>
      ) : value === null || value === undefined ? (
        <p className="ckpt-note">{t('noValue')}</p>
      ) : (
        <JsonTree value={value} depth={1} toolbar={false} />
      )}
    </li>
  );
}

type Tab = 'conversation' | 'state' | 'writes' | 'metadata';

export function CheckpointView({ view, onOpen }: { view: Checkpoint; onOpen?: (id: string) => void }) {
  const t = useTranslations('settings.platform.system.data.viewers.checkpoint');
  const tCommon = useTranslations('common');
  const [tab, setTab] = useState<Tab>('conversation');
  const messages = view.messages ?? [];
  const channels = view.channels ?? {};
  const writes = view.writes ?? [];
  const tokens = messages.reduce((n, m) => n + (m.usage?.total_tokens ?? 0), 0);
  const knownSource = !!view.source && Object.hasOwn(SOURCE_TONES, view.source);
  const tabs: { id: Tab; count?: number }[] = [
    { id: 'conversation', count: messages.length },
    { id: 'state', count: Object.keys(channels).length },
    { id: 'writes', count: writes.length },
    { id: 'metadata' },
  ];
  return (
    <div className="ckpt">
      <dl className="ckpt-facts">
        <div>
          <dt>{t('step')}</dt>
          <dd>
            {view.step ?? '—'}
            {view.source && (
              <Badge
                variant={knownSource ? SOURCE_TONES[view.source] : 'neutral'}
                title={knownSource ? t('sourceHint', { source: view.source }) : undefined}
              >
                {view.source}
              </Badge>
            )}
          </dd>
        </div>
        <div>
          <dt>{tCommon('saved')}</dt>
          <dd title={view.created_at ? absoluteTime(view.created_at) : undefined}>
            <RelativeTime iso={view.created_at} />
          </dd>
        </div>
        <div>
          <dt>{t('messages')}</dt>
          <dd>{formatCount(messages.length)}</dd>
        </div>
        {tokens > 0 && (
          <div>
            <dt>{t('tokensLabel')}</dt>
            <dd>{formatCount(tokens)}</dd>
          </div>
        )}
      </dl>
      <dl className="ckpt-ids">
        <div>
          <dt>{t('agent')}</dt>
          <dd>
            <code className="data-mono">{view.agent_id ?? '—'}</code>
          </dd>
        </div>
        <div>
          <dt>{t('thread')}</dt>
          <dd>
            <code className="data-mono ckpt-id" title={view.thread_id ?? undefined}>
              {view.thread_id ?? '—'}
            </code>
            {view.thread_id && <CopyButton value={view.thread_id} label={t('copyThread')} />}
          </dd>
        </div>
        {view.checkpoint_ns && (
          <div>
            <dt>{tCommon('namespace')}</dt>
            <dd>
              <code className="data-mono">{view.checkpoint_ns}</code>
            </dd>
          </div>
        )}
        <div>
          <dt>{t('checkpoint')}</dt>
          <dd>
            <code className="data-mono ckpt-id">{view.checkpoint_id ?? '—'}</code>
            {view.checkpoint_id && <CopyButton value={view.checkpoint_id} label={t('copyCheckpoint')} />}
          </dd>
        </div>
        <div>
          <dt>{tCommon('previous')}</dt>
          <dd>
            {view.parent_entry && onOpen ? (
              <button type="button" className="data-link ckpt-previous" onClick={() => onOpen(view.parent_entry as string)}>
                <ArrowLeft size={12} aria-hidden="true" /> {t('stepBefore')}
              </button>
            ) : view.parent_id ? (
              <code className="data-mono ckpt-id">{view.parent_id}</code>
            ) : (
              <span className="data-muted">{t('firstStep')}</span>
            )}
          </dd>
        </div>
      </dl>
      <Tabs
        variant="segmented"
        label={t('views')}
        className="ckpt-tabs w-fit"
        value={tab}
        onChange={setTab}
        items={tabs.map((item) => ({ id: item.id, label: t(`tabs.${item.id}`), count: item.count || undefined }))}
      />
      {tab === 'conversation' &&
        (messages.length ? (
          <ol className="ckpt-messages">
            {messages.map((m, i) => (
              <Message key={m.id ?? i} message={m} />
            ))}
          </ol>
        ) : (
          <EmptyState
            icon={<MessageSquare size={22} strokeWidth={1.5} />}
            title={t('noMessagesTitle')}
            description={t('noMessagesText')}
          />
        ))}
      {tab === 'state' &&
        (Object.keys(channels).length ? (
          <JsonTree value={channels} depth={2} />
        ) : (
          <EmptyState icon={<Inbox size={22} strokeWidth={1.5} />} title={t('noStateTitle')} description={t('noStateText')} />
        ))}
      {tab === 'writes' &&
        (writes.length ? (
          <ol className="ckpt-writes">
            {writes.map((w, i) => (
              <Write key={`${w.task_id}-${w.index}-${i}`} write={w} />
            ))}
          </ol>
        ) : (
          <EmptyState icon={<Inbox size={22} strokeWidth={1.5} />} title={t('noWritesTitle')} description={t('noWritesText')} />
        ))}
      {tab === 'metadata' && <JsonTree value={view.metadata ?? {}} depth={2} />}
    </div>
  );
}

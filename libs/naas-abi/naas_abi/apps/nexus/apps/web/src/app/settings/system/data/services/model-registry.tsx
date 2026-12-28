'use client';

import './model-registry.css';

import { Cpu, Layers, Sparkles, Star } from 'lucide-react';
import { formatCount, parseJson } from '../data-model';
import type { ResourceDetail, ResourceEntry } from '../data-types';
import { Badge } from '@/components/ui/badge';
import { CopyButton } from '@/components/ui/copy-button';
import { JsonTree } from '../viewers/json-tree';
import { useTranslations } from 'next-intl';
import { formatter } from '@/i18n/format';
import { useText, type Text } from '@/i18n/message';
import { dm, navLabel, noun, Say } from '../data-text';
import type { ServiceView } from './types';

/** 200000 → "200K", 1048576 → "1M". */
export function formatTokens(value: number | string | undefined | null): string {
  const n = Number(value);
  if (!value || Number.isNaN(n) || n <= 0) return '—';
  if (n >= 1_000) return formatter().number(n, { notation: 'compact', maximumFractionDigits: n >= 1_000_000 ? 1 : 0 });
  return formatCount(n);
}

/** A USD amount per million tokens, short. */
export function formatPrice(value: number | string | undefined | null): Text {
  const n = Number(value);
  if (value === undefined || value === null || value === '' || Number.isNaN(n)) return '—';
  if (n === 0) return dm('services.modelRegistry.free');
  return formatter().number(n, {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: 0,
    maximumFractionDigits: n >= 10 ? 2 : 3,
  });
}

/** "$15 / $75": a price pair (in / out). */
function PricePair({ input, output }: { input: Text; output: Text }) {
  const text = useText();
  return <>{`${text(input)} / ${text(output)}`}</>;
}

/** An OpenRouter-style per-token price as USD per million tokens. */
export function perMillion(value: unknown): number | null {
  const n = Number(value);
  if (value === undefined || value === null || value === '' || Number.isNaN(n)) return null;
  return n * 1_000_000;
}

function KindBadge({ kind }: { kind: string | undefined }) {
  if (!kind) return null;
  return (
    <>
      {kind.split(',').map((k) => {
        const name = k.trim();
        return (
          <Badge key={name} variant={name === 'embedding' ? 'primary' : 'info'}>
            {name === 'embedding' ? <Layers size={11} aria-hidden="true" /> : <Sparkles size={11} aria-hidden="true" />}
            {name}
          </Badge>
        );
      })}
    </>
  );
}

function DefaultBadges({ value }: { value: string | undefined }) {
  const t = useTranslations('settings.platform.system.data.services.modelRegistry');
  if (!value) return null;
  return (
    <>
      {value.split(',').map((d) => (
        <Badge key={d} variant="warning" title={t('defaultTitle', { kind: d.trim() })}>
          <Star size={11} aria-hidden="true" /> {t('defaultBadge', { kind: d.trim() })}
        </Badge>
      ))}
    </>
  );
}

function BackupBadges({ value }: { value: string | undefined }) {
  const t = useTranslations('settings.platform.system.data.services.modelRegistry');
  if (!value) return null;
  return (
    <>
      {value.split(',').map((d) => (
        <Badge key={d} title={t('backupTitle', { kind: d.trim() })}>
          {t('backupBadge', { kind: d.trim() })}
        </Badge>
      ))}
    </>
  );
}

function providers(entry: ResourceEntry): string[] {
  return (entry.attributes.providers ?? '')
    .split(',')
    .map((p) => p.trim())
    .filter(Boolean);
}

function ModelCard({ entry }: { entry: ResourceEntry }) {
  const a = entry.attributes;
  return (
    <div className="data-models-card">
      {a.display_name && a.display_name !== entry.name && <p className="data-models-name">{a.display_name}</p>}
      {a.summary && <p className="data-models-summary own-direction" dir="auto">{a.summary}</p>}
      <span className="data-models-providers">
        {providers(entry).map((p) => (
          <Badge key={p} mono>
            {p}
          </Badge>
        ))}
      </span>
    </div>
  );
}

interface SheetModel {
  provider: string;
  model_id: string;
  kind: string;
  name?: string | null;
  description?: string | null;
  context_window?: number | null;
  dimensions?: number | null;
  pricing?: Record<string, unknown> | null;
  top_provider?: Record<string, unknown> | null;
  architecture?: Record<string, unknown> | null;
  supported_parameters?: string[] | null;
}

interface Sheet {
  canonical_id: string;
  default_for: string[];
  /** Who is asked for this model, first to last; absent from an older API. */
  answers?: { model: string; provider: string | null }[];
  models: SheetModel[];
}

function sheetOf(detail: ResourceDetail): Sheet | null {
  const value = detail.view?.type === 'json' ? (detail.view as { value: unknown }).value : parseJson(detail.content?.text);
  if (!value || typeof value !== 'object' || !('models' in (value as object))) return null;
  return value as Sheet;
}

function Tile({ label, value, hint }: { label: string; value: Text; hint?: string }) {
  const text = useText();
  return (
    <div className="data-models-tile">
      <span className="data-models-tile-label">{label}</span>
      <span className="data-models-tile-value">{text(value)}</span>
      {hint && <span className="data-models-tile-hint">{hint}</span>}
    </div>
  );
}

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.map(String) : [];
}

export function ModelSheet({ detail }: { detail: ResourceDetail }) {
  const t = useTranslations('settings.platform.system.data.services.modelRegistry');
  const sheet = sheetOf(detail);
  if (!sheet) return null;
  const a = detail.entry.attributes;
  const first = sheet.models[0];
  const description = sheet.models.find((m) => m.description)?.description;
  const parameters = [...new Set(sheet.models.flatMap((m) => m.supported_parameters ?? []))].sort();
  const inputs = [...new Set(sheet.models.flatMap((m) => strings(m.architecture?.input_modalities)))];
  const outputs = [...new Set(sheet.models.flatMap((m) => strings(m.architecture?.output_modalities)))];
  const embedding = first?.kind === 'embedding';
  const answers = sheet.answers ?? [];
  // Said once: by the answer order when there is one, else on the provider's row.
  const markFirst = answers.length < 2 && new Set(sheet.models.map((m) => m.provider)).size > 1;
  return (
    <div className="data-models-sheet">
      <header className="data-models-sheet-head">
        <h3 className="data-models-sheet-title">{a.display_name || sheet.canonical_id}</h3>
        <span className="data-models-sheet-badges">
          <KindBadge kind={a.kind} />
          <DefaultBadges value={a.default} />
          <BackupBadges value={a.backup} />
        </span>
      </header>
      {description && <p className="data-models-description own-direction" dir="auto">{description}</p>}
      <div className="data-models-tiles">
        {embedding ? (
          <Tile label={t('dimensions')} value={a.dimensions ? formatCount(Number(a.dimensions)) : '—'} />
        ) : (
          <>
            <Tile label={t('context')} value={formatTokens(a.context_window)} hint={t('tokens')} />
            <Tile label={t('maxOutput')} value={formatTokens(a.max_output_tokens)} hint={t('tokens')} />
          </>
        )}
        <Tile label={t('input')} value={formatPrice(a.input_price)} hint={t('perMillion')} />
        {!embedding && <Tile label={t('output')} value={formatPrice(a.output_price)} hint={t('perMillion')} />}
      </div>
      <section className="data-section">
        <h4 className="data-section-title">{t('providersCount', { count: sheet.models.length })}</h4>
        <table className="data-kv data-models-providers-table">
          <thead>
            <tr>
              <th>{t('provider')}</th>
              <th>{t('modelId')}</th>
              <th className="data-align-end">{t('context')}</th>
              <th className="data-align-end">{t('inOutPerMillion')}</th>
            </tr>
          </thead>
          <tbody>
            {sheet.models.map((m) => (
              <tr key={`${m.provider}:${m.model_id}`}>
                <td>
                  <Badge mono>{m.provider}</Badge>
                  {markFirst && m === first && (
                    <>
                      {' '}
                      <Badge variant="warning">{t('askedFirst')}</Badge>
                    </>
                  )}
                </td>
                <td>
                  <span className="data-models-id">
                    <code className="data-mono">{m.model_id}</code>
                    <CopyButton value={m.model_id} label={t('copyModelId')} />
                  </span>
                </td>
                <td className="data-align-end data-num">{formatTokens(m.context_window)}</td>
                <td className="data-align-end data-num">
                  <PricePair input={formatPrice(perMillion(m.pricing?.prompt))} output={formatPrice(perMillion(m.pricing?.completion))} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      {answers.length > 1 && (
        <section className="data-section">
          <h4 className="data-section-title">{t('answerOrder')}</h4>
          <p className="data-models-modalities data-muted">{t('answerOrderHint')}</p>
          <ol className="data-models-answers">
            {answers.map((a) => (
              <li key={`${a.model}:${a.provider}`}>
                <code className="data-mono">{a.model}</code> <Badge mono>{a.provider}</Badge>
              </li>
            ))}
          </ol>
        </section>
      )}
      {(inputs.length > 0 || outputs.length > 0) && (
        <section className="data-section">
          <h4 className="data-section-title">{t('modalities')}</h4>
          <p className="data-models-modalities">
            {inputs.join(', ') || '—'} <span className="data-muted">→</span> {outputs.join(', ') || '—'}
          </p>
        </section>
      )}
      {parameters.length > 0 && (
        <section className="data-section">
          <h4 className="data-section-title">{t('parameters')}</h4>
          <span className="data-models-chips">
            {parameters.map((p) => (
              <Badge key={p} mono>
                {p}
              </Badge>
            ))}
          </span>
        </section>
      )}
      <section className="data-section">
        <h4 className="data-section-title">{t('registryEntry')}</h4>
        <JsonTree value={sheet} depth={1} />
      </section>
    </div>
  );
}

export const modelRegistryView: ServiceView = {
  name: 'model_registry',
  label: navLabel('models'),
  description: dm('services.modelRegistry.description'),
  icon: Cpu,
  readOnly: true,
  noun: noun('model'),
  entryIcon: (entry) => ((entry.attributes.kind ?? '').includes('embedding') ? Layers : Sparkles),
  level: () => ({
    layout: 'cards',
    card: (entry) => <ModelCard entry={entry} />,
    columns: [
      {
        id: 'context',
        label: dm('services.modelRegistry.contextOut'),
        width: '1fr',
        render: (e) =>
          e.attributes.dimensions ? (
            <span className="data-num">
              <Say text={dm('services.modelRegistry.dims', { count: e.attributes.dimensions })} />
            </span>
          ) : (
            <span className="data-num">
              {formatTokens(e.attributes.context_window)}
              {e.attributes.max_output_tokens ? ` · ${formatTokens(e.attributes.max_output_tokens)}` : ''}
            </span>
          ),
      },
      {
        id: 'price',
        label: dm('services.modelRegistry.inOutPrice'),
        width: '1fr',
        render: (e) => (
          <span className="data-num">
            {e.attributes.input_price || e.attributes.output_price ? (
              <PricePair input={formatPrice(e.attributes.input_price)} output={formatPrice(e.attributes.output_price)} />
            ) : (
              '—'
            )}
          </span>
        ),
      },
    ],
    emptyTitle: dm('services.modelRegistry.emptyTitle'),
    emptyText: dm('services.modelRegistry.emptyText'),
  }),
  badges: (entry) => (
    <>
      <KindBadge kind={entry.attributes.kind} />
      <DefaultBadges value={entry.attributes.default} />
      <BackupBadges value={entry.attributes.backup} />
    </>
  ),
  facts: (detail) => [
    { label: dm('services.modelRegistry.providers'), value: providers(detail.entry).join(', ') || '—' },
    { label: dm('services.modelRegistry.context'), value: formatTokens(detail.entry.attributes.context_window) },
  ],
  preview: (detail) => (sheetOf(detail) ? <ModelSheet detail={detail} /> : null),
};

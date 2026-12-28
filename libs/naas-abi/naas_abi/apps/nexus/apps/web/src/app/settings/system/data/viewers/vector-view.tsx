'use client';

/** An embedding: its shape at a glance, then its metadata. */
import { useFormatter, useTranslations } from 'next-intl';
import { JsonTree } from './json-tree';

const BARS = 96;

function stats(values: number[]) {
  if (!values.length) return { min: 0, max: 0, mean: 0 };
  let min = Infinity;
  let max = -Infinity;
  let sum = 0;
  for (const v of values) {
    min = Math.min(min, v);
    max = Math.max(max, v);
    sum += v;
  }
  return { min, max, mean: sum / values.length };
}

export function VectorBars({ components }: { components: number[] }) {
  const t = useTranslations('settings.platform.system.data.viewers.vector');
  const shown = components.slice(0, BARS);
  const peak = Math.max(1e-9, ...shown.map((v) => Math.abs(v)));
  const width = 100 / Math.max(1, shown.length);
  return (
    <svg className="vector-bars" viewBox="0 0 100 40" preserveAspectRatio="none" role="img" aria-label={t('components')}>
      <line x1="0" x2="100" y1="20" y2="20" className="vector-axis" />
      {shown.map((v, i) => {
        const h = (Math.abs(v) / peak) * 19;
        return (
          <rect
            key={i}
            x={i * width + width * 0.12}
            width={width * 0.76}
            y={v >= 0 ? 20 - h : 20}
            height={Math.max(h, 0.4)}
            className={v >= 0 ? 'vector-bar-pos' : 'vector-bar-neg'}
          />
        );
      })}
    </svg>
  );
}

export function VectorView({
  dimension,
  components,
  norm,
  metadata,
}: {
  dimension: number;
  components: number[];
  norm?: number | null;
  metadata?: unknown;
}) {
  const t = useTranslations('settings.platform.system.data.viewers.vector');
  const format = useFormatter();
  const fixed = (value: number) => format.number(value, { minimumFractionDigits: 3, maximumFractionDigits: 3 });
  const strong = (chunks: React.ReactNode) => <strong>{chunks}</strong>;
  const s = stats(components);
  const hasMeta = metadata !== undefined && metadata !== null && Object.keys(metadata as object).length > 0;
  return (
    <div className="vector">
      <div className="vector-card">
        <div className="vector-stats">
          <span>{t.rich('dimensions', { count: dimension, strong })}</span>
          {norm !== null && norm !== undefined && <span>{t.rich('norm', { value: fixed(norm), strong })}</span>}
          <span>{t.rich('min', { value: fixed(s.min), strong })}</span>
          <span>{t.rich('max', { value: fixed(s.max), strong })}</span>
        </div>
        <VectorBars components={components} />
        <p className="data-muted">
          {components.length < dimension
            ? t('firstOf', { shown: Math.min(components.length, BARS), dimension })
            : t('shown', { count: Math.min(components.length, BARS) })}
        </p>
      </div>
      {hasMeta && (
        <section className="data-section">
          <h4 className="data-section-title">{t('metadata')}</h4>
          <JsonTree value={metadata} />
        </section>
      )}
    </div>
  );
}

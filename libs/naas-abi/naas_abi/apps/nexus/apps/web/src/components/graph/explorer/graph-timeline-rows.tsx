'use client';

/**
 * Timeline's rows (#2028): one line per individual, grouped by class, its interval as a bar and
 * its events as points. A side its dates do not state fades out to the edge. The individuals the
 * period cannot decide on, then those without a date, come after, each in a group of its own.
 */
import { memo, useMemo, type ReactNode } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import { Loading } from '@/components/ui/spinner';
import type { BfoBucketDef } from '@/lib/bfo-buckets';
import { axisPosition, rowShape, timelineGroups, writtenDate, type TimelineAxis, type TimelineItem } from '@/lib/graph-timeline';
import type { TimelinePages } from './use-timeline-pages';

export function GraphTimelineRows({
  dated,
  undated,
  axis,
  bucketOf,
  labels,
  selected,
  onSelect,
}: {
  dated: TimelinePages;
  undated: TimelinePages;
  /** `null` when no row carries a date. */
  axis: TimelineAxis | null;
  bucketOf: (classUri: string) => BfoBucketDef;
  labels: Map<string, string>;
  selected: string | null;
  onSelect: (item: TimelineItem) => void;
}) {
  const t = useTranslations('graph.timelineMode');
  const te = useTranslations('graph.exploreMode');
  const format = useFormatter();
  const nowAt = axis ? axisPosition(Date.now(), axis) : 0;
  const row = (item: TimelineItem) => (
    <TimelineRow key={item.uri} item={item} axis={axis} color={bucketOf(item.class_uri ?? '').color} selected={item.uri === selected} onSelect={onSelect} />
  );
  const groups = useMemo(() => timelineGroups(dated.items.filter((item) => item.status !== 'maybe'), bucketOf, labels), [dated.items, bucketOf, labels]);
  const uncertain = useMemo(() => dated.items.filter((item) => item.status === 'maybe'), [dated.items]);
  return (
    <div className="graph-timeline" role="group" aria-label={t('views.process')}>
      {axis ? (
        <div className="graph-timeline-axis" aria-hidden="true">
          <span />
          {/* Time reads left to right in every language (#2241, D4); the names column mirrors. */}
          <span className="graph-timeline-track" dir="ltr">
            {axis.marks.map((mark) => (
              <span key={mark.at} className="graph-timeline-mark" style={{ insetInlineStart: `${mark.x}%` }}>
                {format.dateTime(new Date(mark.at), axis.format)}
              </span>
            ))}
          </span>
        </div>
      ) : null}
      <div className="graph-timeline-body">
        {axis ? (
          <div className="graph-timeline-rules" aria-hidden="true">
            <span />
            <span className="graph-timeline-track" dir="ltr">
              {axis.marks.map((mark) => (
                <span key={mark.at} className="graph-timeline-rule" style={{ insetInlineStart: `${mark.x}%` }} />
              ))}
              {nowAt > 0 && nowAt < 100 ? <span className="graph-timeline-rule is-now" title={t('now')} style={{ insetInlineStart: `${nowAt}%` }} /> : null}
            </span>
          </div>
        ) : null}
        {groups.map((group) => (
          <TimelineGroup key={group.classUri} title={group.label || te('noClass')} color={group.bucket.color} count={group.items.length}>
            {group.items.map(row)}
          </TimelineGroup>
        ))}
        {uncertain.length ? (
          <TimelineGroup title={t('uncertain')} hint={t('uncertainHint')} count={uncertain.length}>
            {uncertain.map(row)}
          </TimelineGroup>
        ) : null}
        <More pages={dated} />
        {undated.items.length ? (
          <TimelineGroup title={t('undated')} hint={t(undated.items.some((item) => item.recorded) ? 'undatedRecordedHint' : 'undatedHint')} count={undated.items.length} more={undated.hasMore}>
            {undated.items.map(row)}
          </TimelineGroup>
        ) : null}
        {undated.items.length ? <More pages={undated} /> : null}
      </div>
    </div>
  );
}

function More({ pages }: { pages: TimelinePages }) {
  const t = useTranslations('graph.timelineMode');
  const tc = useTranslations('common');
  if (pages.loading) return <Loading label={t('loading')} />;
  if (!pages.hasMore) return null;
  return (
    <button type="button" className="graph-link-row graph-timeline-more" onClick={pages.more}>
      {tc('loadMore')}
    </button>
  );
}

function TimelineGroup({ title, hint, color, count, more = false, children }: { title: string; hint?: string; color?: string; count: number; more?: boolean; children: ReactNode }) {
  const format = useFormatter();
  return (
    <section className="graph-timeline-group" aria-label={title}>
      <h4 title={hint}>
        {color ? <span className="graph-check-swatch" style={{ background: color }} /> : null}
        {title}
        <small>{`${format.number(count)}${more ? '+' : ''}`}</small>
      </h4>
      {hint ? <p className="graph-timeline-hint">{hint}</p> : null}
      {children}
    </section>
  );
}

const TimelineRow = memo(function TimelineRow({ item, axis, color, selected, onSelect }: { item: TimelineItem; axis: TimelineAxis | null; color: string; selected: boolean; onSelect: (item: TimelineItem) => void }) {
  const t = useTranslations('graph.timelineMode');
  const format = useFormatter();
  const recorded = item.recorded ? t('recordedOn', { date: writtenDate(format, item.recorded.value) }) : '';
  // "Oct 1, 2019 – Mar 15, 2021", an unknown side said; its events, when it has no interval.
  const when = () => {
    const events = item.dates.filter((date) => date.kind === 'event').map((date) => writtenDate(format, date.value));
    if (!item.start && !item.end) return events.length ? format.list(events, { type: 'unit' }) : recorded || t('noDate');
    const start = item.start ? writtenDate(format, item.start) : t('startUnknown');
    const end = item.end ? writtenDate(format, item.end) : t('endUnknown');
    return t('interval', { start, end });
  };
  const shape = axis ? rowShape(item, axis) : null;
  const name = item.label || item.uri;
  const said = item.contradictory ? `${when()} · ${t('contradictory')}` : when();
  return (
    <button type="button" className="graph-timeline-row" aria-pressed={selected} title={`${name}\n${said}`} onClick={() => onSelect(item)}>
      <span dir="auto" className="graph-timeline-name own-direction">{name}</span>
      <span className="sr-only">{said}</span>
      <span className="graph-timeline-track" dir="ltr" aria-hidden="true">
        {shape?.recorded ? (
          <span className="graph-timeline-point is-recorded" style={{ insetInlineStart: `${shape.recorded.x}%`, width: `${shape.recorded.width}%` }} />
        ) : !item.dates.length ? (
          <span className="graph-timeline-nodate">{recorded || t('noDate')}</span>
        ) : null}
        {shape?.bar ? (
          <span
            className={['graph-timeline-bar', shape.bar.openStart && 'is-open-start', shape.bar.openEnd && 'is-open-end'].filter(Boolean).join(' ')}
            style={{ insetInlineStart: `${shape.bar.x}%`, width: `${shape.bar.width}%`, color }}
          />
        ) : null}
        {shape?.points.map((point) => (
          <span key={`${point.value}|${point.x}`} className="graph-timeline-point" style={{ insetInlineStart: `${point.x}%`, width: `${point.width}%`, color }} />
        ))}
      </span>
    </button>
  );
});

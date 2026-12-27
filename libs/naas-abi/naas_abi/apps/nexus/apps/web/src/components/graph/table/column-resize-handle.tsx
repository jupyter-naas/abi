'use client';

import { useTranslations } from 'next-intl';
import { inlineStep } from '@/i18n/bidi';
import type { GraphTableSizing } from './use-graph-table-sizing';
import './graph-table.css';

export function ColumnResizeHandle({ id, label, sizing }: {
  id: string;
  label: string;
  sizing: GraphTableSizing;
}) {
  const t = useTranslations('graph.columnResizeHandle');
  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={t('label', { column: label })}
      aria-valuemin={sizing.minWidth(id)}
      aria-valuenow={Math.round(sizing.colWidths[id] ?? 160)}
      tabIndex={0}
      title={t('hint')}
      data-column-resize=""
      data-testid={`column-resize-${id}`}
      className={`graph-table-resize${sizing.activeResizeCol === id ? ' is-resizing' : ''}`}
      onPointerDown={(event) => sizing.startResize(event, id)}
      onClick={(event) => event.stopPropagation()}
      onDoubleClick={(event) => { event.stopPropagation(); sizing.autoFit(id); }}
      onDragStart={(event) => { event.preventDefault(); event.stopPropagation(); }}
      onKeyDown={(event) => {
        if (!['ArrowLeft', 'ArrowRight', 'Enter'].includes(event.key)) return;
        event.preventDefault();
        event.stopPropagation();
        if (event.key === 'Enter') sizing.autoFit(id);
        else sizing.setWidth(id, (sizing.colWidths[id] ?? 160) +
          // The arrow toward the end of the line widens the column.
          (inlineStep(event.key, event.currentTarget) ?? 0) * (event.shiftKey ? 40 : 10));
      }}
    />
  );
}

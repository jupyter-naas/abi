'use client';

import { useEffect, useRef, useState } from 'react';
import { Settings2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import type { MessageKey } from '@/i18n/message';
import { Tabs } from '@/components/ui/tabs';
import { cn } from '@/lib/utils';
import {
  GRAPH_PARAM_DEFS,
  GRAPH_VIEWS,
  PROCESS_COUNT_DEF,
  formatParamValue,
  type GraphParams,
  type GraphView,
} from './event-graph-params';

/**
 * The cockpit's `renderParamsPanel`: a gear popover with a 2D/3D tab strip and
 * every parameter it exposes, plus a reset.
 */
export function EventGraphParamsPanel({
  params,
  onChange,
  onSwitchView,
  onReset,
}: {
  params: GraphParams;
  onChange: (key: string, value: string | number | boolean) => void;
  onSwitchView: (view: GraphView) => void;
  onReset: () => void;
}) {
  const t = useTranslations('settings.platform.system.events');
  const tAll = useTranslations();
  // A parameter's words: `params.<key>.label`, `.hint`, `.options.<value>`.
  const word = (key: string, part: string) => tAll(`settings.platform.system.events.params.${key}.${part}` as MessageKey);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [open]);

  const renderRange = (
    key: string,
    def: { min: number; max: number; step: number },
    value: number,
  ) => (
    <label key={key} className="block space-y-1">
      <span className="flex items-baseline justify-between text-[11px]">
        <span>{word(key, 'label')}</span>
        <strong className="font-mono text-[10px]">{formatParamValue(key, value)}</strong>
      </span>
      <input
        type="range"
        min={def.min}
        max={def.max}
        step={def.step}
        value={value}
        onChange={(e) => onChange(key, Number(e.target.value))}
        className="h-1 w-full"
      />
      <em className="block text-[10px] not-italic leading-snug text-muted-foreground">{word(key, 'hint')}</em>
    </label>
  );

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-haspopup="true"
        title={t('paramsButton')}
        aria-label={t('paramsButton')}
        className={cn(
          'rounded border bg-background/80 p-1.5 text-muted-foreground hover:text-foreground',
          open && 'text-foreground',
        )}
      >
        <Settings2 size={13} />
      </button>

      {open && (
        <div className="absolute bottom-full right-0 z-30 mb-1 max-h-[70vh] w-80 overflow-y-auto rounded-lg border bg-background p-3 shadow-lg">
          <Tabs
            variant="segmented"
            label={t('viewTabs')}
            value={params.view as GraphView}
            onChange={onSwitchView}
            items={GRAPH_VIEWS.map((view) => ({ id: view, label: t(`views.${view}`) }))}
          />

          <p className="mt-2 text-[10px] leading-snug text-muted-foreground">
            {params.view === '3d'
              ? t('view3dHelp')
              : t('view2dHelp')}
          </p>

          <div className="mt-3 space-y-3">
            {renderRange('processCount', PROCESS_COUNT_DEF, params.processCount)}

            {Object.entries(GRAPH_PARAM_DEFS).map(([key, def]) => {
              if (def.type === 'select') {
                return (
                  <label key={key} className="block space-y-1">
                    <span className="text-[11px]">{word(key, 'label')}</span>
                    <select
                      value={String(params[key])}
                      onChange={(e) => onChange(key, e.target.value)}
                      className="w-full rounded border bg-transparent px-1.5 py-1 text-[11px]"
                    >
                      {def.options.map((option) => (
                        <option key={option.value} value={option.value}>
                          {word(key, `options.${option.value}`)}
                        </option>
                      ))}
                    </select>
                    <em className="block text-[10px] not-italic leading-snug text-muted-foreground">{word(key, 'hint')}</em>
                  </label>
                );
              }
              if (def.type === 'toggle') {
                return (
                  <label key={key} className="block space-y-1">
                    <span className="flex items-center justify-between text-[11px]">
                      <span>{word(key, 'label')}</span>
                      <input
                        type="checkbox"
                        checked={Boolean(params[key])}
                        onChange={(e) => onChange(key, e.target.checked)}
                        className="h-3 w-3"
                      />
                    </span>
                    <em className="block text-[10px] not-italic leading-snug text-muted-foreground">{word(key, 'hint')}</em>
                  </label>
                );
              }
              return renderRange(key, def, Number(params[key]));
            })}
          </div>

          <button
            type="button"
            onClick={onReset}
            className="mt-3 w-full rounded border px-2 py-1 text-[11px] hover:bg-workspace-accent-10 hover:text-workspace-accent"
          >
            {t('resetDefaults')}
          </button>
        </div>
      )}
    </div>
  );
}

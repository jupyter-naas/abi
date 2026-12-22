'use client';

import { useEffect, useId, useMemo, useState } from 'react';
import { useDismiss } from '@/hooks/use-dismiss';
import { Filter, Search } from 'lucide-react';
import { msg, useText, type Text } from '@/i18n/message';
import { useTranslations } from 'next-intl';

export type MapsRegionFilter =
  | { mode: 'all' }
  | { mode: 'none' }
  | { mode: 'some'; regions: ReadonlySet<string> };

export function mapsRegionFilterAll(): MapsRegionFilter {
  return { mode: 'all' };
}

export function isRegionFilterActive(filter: MapsRegionFilter): boolean {
  return filter.mode !== 'all';
}

export function mapsRegionFilterLabel(
  selected: MapsRegionFilter,
  allCount: number,
): Text {
  if (selected.mode === 'all') return msg('maps.regionFilter.all');
  if (selected.mode === 'none') return msg('maps.regionFilter.none');
  if (selected.regions.size === 1) return [...selected.regions][0];
  if (selected.regions.size === allCount) return msg('maps.regionFilter.all');
  return msg('maps.regionFilter.some', { count: selected.regions.size });
}

export interface MapsRegionFilterControlProps {
  regions: readonly string[];
  selected: MapsRegionFilter;
  onChange: (next: MapsRegionFilter) => void;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

/** Continent multi-select (default label: All regions). */
export function MapsRegionFilterControl({
  regions,
  selected,
  onChange,
  open,
  onOpenChange,
}: MapsRegionFilterControlProps) {
  const { ref: rootRef } = useDismiss<HTMLSpanElement>(open, onOpenChange);
  const t = useTranslations('maps.regionFilter');
  const tc = useTranslations('common');
  const text = useText();
  const panelId = useId();
  const [draft, setDraft] = useState('');

  const filtered = useMemo(() => {
    const q = draft.trim().toLowerCase();
    if (!q) return regions;
    return regions.filter((r) => r.toLowerCase().includes(q));
  }, [regions, draft]);

  useEffect(() => {
    if (!open) setDraft('');
  }, [open]);

  function isChecked(region: string): boolean {
    if (selected.mode === 'all') return true;
    if (selected.mode === 'none') return false;
    return selected.regions.has(region);
  }

  function toggleRegion(region: string) {
    if (selected.mode === 'all') {
      onChange({ mode: 'some', regions: new Set([region]) });
      return;
    }
    if (selected.mode === 'none') {
      onChange({ mode: 'some', regions: new Set([region]) });
      return;
    }
    const all = new Set(regions);
    const next = new Set(selected.regions);
    if (next.has(region)) {
      next.delete(region);
      onChange(next.size === 0 ? { mode: 'none' } : { mode: 'some', regions: next });
      return;
    }
    next.add(region);
    onChange(next.size === all.size ? { mode: 'all' } : { mode: 'some', regions: next });
  }

  return (
    <span ref={rootRef} className="maps-region-filter">
      <button
        type="button"
        className="maps-record-toggle maps-region-filter__toggle"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        onClick={() => onOpenChange(!open)}
      >
        <Filter size={15} aria-hidden />
        {text(mapsRegionFilterLabel(selected, regions.length))}
      </button>
      {open ? (
        <div
          id={panelId}
          className="maps-region-filter__panel"
          role="dialog"
          aria-label={t('filterBy')}
          onMouseDown={(event) => event.stopPropagation()}
        >
          <label className="maps-region-filter__search">
            <Search size={14} aria-hidden />
            <input
              type="text"
              value={draft}
              placeholder={t('searchPlaceholder')}
              aria-label={t('searchLabel')}
              autoComplete="off"
              onChange={(event) => setDraft(event.target.value)}
            />
          </label>
          <div className="maps-region-filter__actions">
            <button
              type="button"
              className="maps-region-filter__reset"
              onClick={() => onChange({ mode: 'all' })}
            >
              {tc('selectAll')}
            </button>
            <button
              type="button"
              className="maps-region-filter__reset"
              onClick={() => onChange({ mode: 'none' })}
            >
              {t('deselectAll')}
            </button>
          </div>
          <ul className="maps-region-filter__list">
            {filtered.map((region) => (
              <li key={region}>
                <label className="maps-region-filter__option">
                  <input
                    type="checkbox"
                    checked={isChecked(region)}
                    onChange={() => toggleRegion(region)}
                  />
                  <span>{region}</span>
                </label>
              </li>
            ))}
            {!filtered.length ? (
              <li className="maps-region-filter__empty">{t('noMatch')}</li>
            ) : null}
          </ul>
        </div>
      ) : null}
    </span>
  );
}

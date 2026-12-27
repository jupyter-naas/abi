'use client';

import { useEffect, useId, useMemo, useState } from 'react';
import { useDismiss } from '@/hooks/use-dismiss';
import { Filter, Search } from 'lucide-react';
import { msg, useText, type Text } from '@/i18n/message';
import { useTranslations } from 'next-intl';

export type MapsCountryFilter =
  | { mode: 'all' }
  | { mode: 'none' }
  | { mode: 'some'; countries: ReadonlySet<string> };

export function mapsCountryFilterAll(): MapsCountryFilter {
  return { mode: 'all' };
}

export function isCountryFilterActive(filter: MapsCountryFilter): boolean {
  return filter.mode !== 'all';
}

export function mapsCountryFilterLabel(
  selected: MapsCountryFilter,
  allCount: number,
): Text {
  if (selected.mode === 'all') return msg('maps.countryFilter.all');
  if (selected.mode === 'none') return msg('maps.countryFilter.none');
  if (selected.countries.size === 1) return [...selected.countries][0];
  if (selected.countries.size === allCount) return msg('maps.countryFilter.all');
  return msg('maps.countryFilter.some', { count: selected.countries.size });
}

export function pinMatchesCountryFilter(
  country: string | undefined,
  filter: MapsCountryFilter,
): boolean {
  if (filter.mode === 'all') return true;
  if (filter.mode === 'none') return false;
  if (!country) return false;
  return filter.countries.has(country);
}

export interface MapsCountryFilterControlProps {
  countries: readonly string[];
  selected: MapsCountryFilter;
  onChange: (next: MapsCountryFilter) => void;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function MapsCountryFilterControl({
  countries,
  selected,
  onChange,
  open,
  onOpenChange,
}: MapsCountryFilterControlProps) {
  const { ref: rootRef } = useDismiss<HTMLSpanElement>(open, onOpenChange);
  const t = useTranslations('maps.countryFilter');
  const tc = useTranslations('common');
  const text = useText();
  const panelId = useId();
  const [draft, setDraft] = useState('');

  const filtered = useMemo(() => {
    const q = draft.trim().toLowerCase();
    if (!q) return countries;
    return countries.filter((c) => c.toLowerCase().includes(q));
  }, [countries, draft]);

  useEffect(() => {
    if (!open) setDraft('');
  }, [open]);

  function isChecked(country: string): boolean {
    if (selected.mode === 'all') return true;
    if (selected.mode === 'none') return false;
    return selected.countries.has(country);
  }

  function toggleCountry(country: string) {
    const all = new Set(countries);
    if (selected.mode === 'all') {
      onChange({ mode: 'some', countries: new Set([country]) });
      return;
    }
    if (selected.mode === 'none') {
      onChange({ mode: 'some', countries: new Set([country]) });
      return;
    }
    const next = new Set(selected.countries);
    if (next.has(country)) {
      next.delete(country);
      onChange(next.size === 0 ? { mode: 'none' } : { mode: 'some', countries: next });
      return;
    }
    next.add(country);
    onChange(next.size === all.size ? { mode: 'all' } : { mode: 'some', countries: next });
  }

  return (
    <span ref={rootRef} className="maps-country-filter">
      <button
        type="button"
        className="maps-record-toggle maps-country-filter__toggle"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        onClick={() => onOpenChange(!open)}
      >
        <Filter size={15} aria-hidden />
        {text(mapsCountryFilterLabel(selected, countries.length))}
      </button>
      {open ? (
        <div
          id={panelId}
          className="maps-country-filter__panel"
          role="dialog"
          aria-label={t('filterBy')}
          onMouseDown={(event) => event.stopPropagation()}
        >
          <label className="maps-country-filter__search">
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
          <div className="maps-country-filter__actions">
            <button
              type="button"
              className="maps-country-filter__reset"
              onClick={() => onChange({ mode: 'all' })}
            >
              {tc('selectAll')}
            </button>
            <button
              type="button"
              className="maps-country-filter__reset"
              onClick={() => onChange({ mode: 'none' })}
            >
              {t('deselectAll')}
            </button>
          </div>
          <ul className="maps-country-filter__list">
            {filtered.map((country) => (
              <li key={country}>
                <label className="maps-country-filter__option">
                  <input
                    type="checkbox"
                    checked={isChecked(country)}
                    onChange={() => toggleCountry(country)}
                  />
                  <span>{country}</span>
                </label>
              </li>
            ))}
            {!filtered.length ? (
              <li className="maps-country-filter__empty">{t('noMatch')}</li>
            ) : null}
          </ul>
        </div>
      ) : null}
    </span>
  );

}

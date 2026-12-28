'use client';

import { useId, useState } from 'react';
import { useTranslations } from 'next-intl';
import { useDismiss } from '@/hooks/use-dismiss';
import { Globe2 } from 'lucide-react';
import type { MapsGroupBy } from '../lib/maps-country-cluster';

export interface MapsCountryClusterControlProps {
  groupBy: MapsGroupBy;
  onGroupByChange: (by: MapsGroupBy) => void;
  /** Hide when there is nothing to group (no country on pins). */
  visible?: boolean;
}

const GROUP_BY: MapsGroupBy[] = ['feed', 'layer', 'off'];

/** Toolbar "Group" button; its panel picks what to count (by country at low zoom). */
export function MapsCountryClusterControl({
  groupBy,
  onGroupByChange,
  visible = true,
}: MapsCountryClusterControlProps) {
  const t = useTranslations('maps.groupControl');
  const [open, setOpen] = useState(false);
  const { ref: rootRef } = useDismiss<HTMLSpanElement>(open, setOpen);
  const panelId = useId();

  if (!visible) return null;
  const on = groupBy !== 'off';

  return (
    <span ref={rootRef} className="maps-group-control">
      <button
        type="button"
        className="maps-toolbar-icon-btn maps-canvas__toolbar-cluster"
        aria-pressed={on}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        aria-label={t('current', { value: t(`${groupBy}.label`) })}
        title={t('title')}
        onClick={() => setOpen((value) => !value)}
        data-testid="maps-toolbar-country-cluster"
      >
        <Globe2 size={16} strokeWidth={2} aria-hidden />
      </button>
      {open ? (
        <div id={panelId} className="maps-group-panel" role="dialog" aria-label={t('title')}>
          <fieldset className="maps-group-panel__section">
            <legend className="maps-group-panel__title">{t('title')}</legend>
            {GROUP_BY.map((value) => (
              <label key={value} className="maps-group-panel__option" title={t(`${value}.hint`)}>
                <input
                  type="radio"
                  name={`${panelId}-by`}
                  checked={groupBy === value}
                  onChange={() => onGroupByChange(value)}
                />
                <span>{t(`${value}.label`)}</span>
                {value === 'feed' ? <span className="maps-group-panel__default">{t('default')}</span> : null}
              </label>
            ))}
          </fieldset>
        </div>
      ) : null}
    </span>
  );
}

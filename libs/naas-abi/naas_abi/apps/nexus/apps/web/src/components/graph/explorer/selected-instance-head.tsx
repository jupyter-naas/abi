'use client';

import { useTranslations } from 'next-intl';
import { ArrowUpRight, X } from 'lucide-react';

/** The head of the panel of the instance selected on a canvas: its name, its page, and out. */
export function SelectedInstanceHead({ label, onOpen, closeLabel, onClose }: { label: string; onOpen?: () => void; closeLabel: string; onClose: () => void }) {
  const t = useTranslations('graph.exploreMode');
  return (
    <div className="graph-workspace-panel-head">
      <strong dir="auto" className="truncate own-direction" title={label}>{label}</strong>
      {onOpen ? (
        <button type="button" className="graph-icon-button" aria-label={t('openPageOf', { name: label })} title={t('openPage')} onClick={onOpen}>
          <ArrowUpRight size={14} aria-hidden />
        </button>
      ) : null}
      <span className="flex-1" />
      <button type="button" className="graph-icon-button" aria-label={closeLabel} onClick={onClose}>
        <X size={14} aria-hidden />
      </button>
    </div>
  );
}

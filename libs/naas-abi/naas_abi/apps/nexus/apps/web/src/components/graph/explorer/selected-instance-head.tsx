'use client';

import type { ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { ArrowUpRight, X } from 'lucide-react';
import { useText } from '@/i18n/message';
import { bfoBucketName, type BfoBucketDef } from '@/lib/bfo-buckets';
import type { ReadIndividual } from '@/lib/graph-exploration';
import { InstanceInspector } from '../instance-inspector';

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

/** That panel, as Paths and Timeline show it: the head, the class, what the mode adds, then all the instance says. */
export function SelectedInstancePanel({
  instance,
  classLabel = instance.class_label,
  bucket,
  graphUri,
  graphLabel,
  workspaceId,
  closeLabel,
  onClose,
  onOpenIndividual,
  children,
}: {
  instance: ReadIndividual;
  classLabel?: string | null;
  bucket: BfoBucketDef;
  graphUri: string;
  graphLabel: string;
  /** '' outside a workspace: the inspector reads a workspace's graphs. */
  workspaceId: string;
  closeLabel: string;
  onClose: () => void;
  onOpenIndividual?: (uri: string) => void;
  children?: ReactNode;
}) {
  const t = useTranslations('graph.exploreMode');
  const text = useText();
  return (
    <aside className="graph-workspace-panel graph-workspace-right" aria-label={t('selectedInstance')}>
      <SelectedInstanceHead label={instance.label || instance.uri} onOpen={onOpenIndividual ? () => onOpenIndividual(instance.uri) : undefined} closeLabel={closeLabel} onClose={onClose} />
      <p className="graph-workspace-meta">
        <span className="graph-check-swatch" style={{ background: bucket.color }} />
        {[classLabel || t('noClass'), bfoBucketName(bucket, text)].join(' · ')}
      </p>
      {children}
      {workspaceId ? (
        <div className="graph-workspace-inspector">
          <InstanceInspector
            key={instance.uri}
            headless
            instance={{ uri: instance.uri, label: instance.label ?? '', class_uri: instance.class_uri ?? '', class_label: instance.class_label ?? '' }}
            graphUri={instance.graph_uri || graphUri}
            graphLabel={graphLabel}
            workspaceId={workspaceId}
            onClose={onClose}
          />
        </div>
      ) : null}
    </aside>
  );
}

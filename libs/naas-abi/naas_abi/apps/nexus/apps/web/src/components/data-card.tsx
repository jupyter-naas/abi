'use client';

import type { HTMLAttributes, ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';
import { cn } from '@/lib/utils';
import './data-card.css';

/**
 * A gallery card: an icon tile and a title, actions on the right, then badges, a body (or a
 * one-line summary) and facts. Platform's data browser and the datasets dashboards share it.
 */
export function DataCard({
  icon: Icon,
  iconNode,
  title,
  titleHint,
  subtitle,
  actions,
  badges,
  summary,
  children,
  facts,
  selected = false,
  className,
  ...rest
}: {
  /** The icon tile; none leaves the title alone (a workspace's namespace cards). */
  icon?: LucideIcon;
  /** The icon tile's content when it is no Lucide icon (an ontology's topic icon). */
  iconNode?: ReactNode;
  title: ReactNode;
  /** The title's tooltip (the full id when the title is shortened). */
  titleHint?: string;
  /** The identifier under the title, when the title is a label. */
  subtitle?: ReactNode;
  actions?: ReactNode;
  badges?: ReactNode;
  /** The line under the title (muted); ignored when there is a body. */
  summary?: ReactNode;
  /** The card's body, under the badges. */
  children?: ReactNode;
  facts?: { id: string; label: ReactNode; value: ReactNode }[];
  selected?: boolean;
} & Omit<HTMLAttributes<HTMLDivElement>, 'title'>) {
  return (
    <div className={cn('data-card', selected && 'data-card-selected', className)} {...rest}>
      <div className={cn('data-card-head', subtitle ? 'data-card-head--stacked' : undefined)}>
        {Icon ? (
          <span className="data-card-icon">
            <Icon size={16} strokeWidth={1.75} aria-hidden="true" />
          </span>
        ) : iconNode ? (
          <span className="data-card-icon" aria-hidden="true">
            {iconNode}
          </span>
        ) : null}
        {subtitle ? (
          <span className="data-card-heading">
            <span dir="auto" className="data-card-title own-direction" title={titleHint}>
              {title}
            </span>
            <span dir="auto" className="data-card-id own-direction" title={typeof subtitle === 'string' ? subtitle : undefined}>
              {subtitle}
            </span>
          </span>
        ) : (
          <span dir="auto" className="data-card-title own-direction" title={titleHint}>
            {title}
          </span>
        )}
        {actions}
      </div>
      {badges ? <div className="data-card-badges">{badges}</div> : null}
      {children ? <div className="data-card-body">{children}</div> : summary ? <p className="data-card-summary">{summary}</p> : null}
      {facts && facts.length > 0 ? (
        <dl className="data-card-facts">
          {facts.map((fact) => (
            <div key={fact.id}>
              <dt title={typeof fact.label === 'string' ? fact.label : undefined}>{fact.label}</dt>
              <dd>{fact.value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
    </div>
  );
}

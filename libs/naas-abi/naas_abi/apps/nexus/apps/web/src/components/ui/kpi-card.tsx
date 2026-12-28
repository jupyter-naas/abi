'use client';

import { cn } from '@/lib/utils';
import type { ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';

interface KpiCardProps {
  label: string;
  value: string | number;
  /** A line under the value; may hold a link. */
  hint?: ReactNode;
  icon?: LucideIcon;
  trend?: { value: number; label?: string };
  className?: string;
}

export function KpiCard({ label, value, hint, icon: Icon, trend, className }: KpiCardProps) {
  const trendPositive = trend && trend.value >= 0;
  return (
    <div
      className={cn(
        'min-w-0 border border-border/60 bg-card p-5 transition-colors',
        'hover:border-workspace-accent/40',
        className,
      )}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="flex-1 min-w-0">
          <p className="kpi-card-label truncate text-xs font-medium uppercase tracking-wide text-muted-foreground" title={label}>
            {label}
          </p>
          <p className="mt-2 text-3xl font-semibold tracking-tight text-foreground">
            {value}
          </p>
          {hint && <p className="kpi-card-hint mt-1.5 text-xs text-muted-foreground truncate">{hint}</p>}
          {trend && (
            <p
              className={cn(
                'mt-2 inline-flex items-center gap-1 px-1.5 py-0.5 text-caption font-medium',
                trendPositive
                  ? 'bg-workspace-accent-10 text-workspace-accent'
                  : 'bg-destructive/10 text-destructive',
              )}
            >
              {trendPositive ? '▲' : '▼'} {Math.abs(trend.value).toFixed(1)}%
              {trend.label && <span className="text-muted-foreground ms-1">{trend.label}</span>}
            </p>
          )}
        </div>
        {Icon && (
          <div className="flex h-10 w-10 flex-shrink-0 items-center justify-center bg-workspace-accent-10 text-workspace-accent">
            <Icon size={18} />
          </div>
        )}
      </div>
    </div>
  );
}

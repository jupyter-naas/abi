'use client';

import { Skeleton, SkeletonGroup } from '@/components/ui/skeleton';
import './agent-session.css';

/** The shape of a session while it is read: its header, a text, folded steps, and another text. */
export function SessionLoading({ label }: { label: string }) {
  return (
    <SkeletonGroup label={label} className="agent-session-loading">
      <Skeleton className="h-5 w-2/5" />
      <Skeleton className="h-3.5 w-1/4" />
      <Skeleton className="mt-8 h-4 w-11/12" />
      <Skeleton className="h-4 w-3/4" />
      <Skeleton className="mt-3 h-3.5 w-1/2" />
      <Skeleton className="mt-3 h-4 w-5/6" />
      <Skeleton className="h-4 w-2/3" />
    </SkeletonGroup>
  );
}

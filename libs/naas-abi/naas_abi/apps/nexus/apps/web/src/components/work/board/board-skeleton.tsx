'use client';

/** The board while it loads, in the shape of the view that comes: nothing jumps when it is there. */
import { useTranslations } from 'next-intl';
import { Skeleton, SkeletonGroup } from '@/components/ui/skeleton';

const COLUMNS = [2, 1, 2, 3, 2];
const WIDTHS = ['w-3/4', 'w-1/2', 'w-2/3', 'w-5/6'];

export function BoardSkeleton({ rows = false }: { rows?: boolean }) {
  const t = useTranslations('work.board');
  if (rows) {
    return (
      <SkeletonGroup label={t('loading')} className="work-list overflow-hidden">
        {Array.from({ length: 12 }, (_, index) => (
          <div key={index} className="flex h-10 items-center gap-4 border-b border-border px-2">
            <Skeleton className="h-3.5 w-3.5" />
            <Skeleton className="w-8" />
            <Skeleton className={WIDTHS[index % WIDTHS.length]} />
          </div>
        ))}
      </SkeletonGroup>
    );
  }
  return (
    <SkeletonGroup label={t('loading')} className="work-columns overflow-hidden">
      {COLUMNS.map((cards, column) => (
        <div key={column} className="work-column">
          <div className="work-column-header">
            <Skeleton className="w-24" />
          </div>
          <div className="work-column-cards">
            {Array.from({ length: cards }, (_, card) => (
              <div key={card} className="work-card pointer-events-none">
                <Skeleton className="w-1/3" />
                <Skeleton className={`h-4 ${WIDTHS[(column + card) % WIDTHS.length]}`} />
                <Skeleton className="h-1 w-full" />
                <Skeleton className="w-2/5" />
              </div>
            ))}
          </div>
        </div>
      ))}
    </SkeletonGroup>
  );
}

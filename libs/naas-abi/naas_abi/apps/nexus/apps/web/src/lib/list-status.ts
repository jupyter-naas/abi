/**
 * Where a list is (#2064): its read in flight, failed, answered with nothing, or with rows.
 * A list shows its empty state only once a read answered with no item, and a failure says so
 * (with a retry) instead of showing empty.
 */
export type ListStatus = 'loading' | 'error' | 'empty' | 'ready';

export function listStatus({
  loading,
  error = null,
  count,
}: {
  /** A read is in flight and nothing it would replace is shown yet. */
  loading: boolean;
  /** Why the last read failed, if it did. */
  error?: string | null;
  count: number;
}): ListStatus {
  if (loading) return 'loading';
  if (error) return 'error';
  return count === 0 ? 'empty' : 'ready';
}

/** A page header's count: the final number, or none while the list is not read (never a partial one). */
export function countBadge(status: ListStatus, count: number, noun: string, plural = `${noun}s`): string | undefined {
  if (status !== 'ready' && status !== 'empty') return undefined;
  return `${count} ${count === 1 ? noun : plural}`;
}

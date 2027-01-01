'use client';

import { useEffect, useRef, useState } from 'react';
import { isWorkError } from '@/lib/work/api';
import type { Read } from '@/lib/work/project-page';

const LOADING = { state: 'loading' } as const;

/**
 * What `read` gave last for `key` (null: nothing to read), again at each `turn`. The last answer
 * stays while it is read again; a failure replaces it: an old answer must not say that all is well.
 */
export function useRead<T>(key: string | null, turn: number, read: (signal: AbortSignal) => Promise<T>): Read<T> {
  const [held, setHeld] = useState<{ key: string | null; read: Read<T> }>({ key: null, read: LOADING });
  const latest = useRef(read);
  latest.current = read;
  useEffect(() => {
    if (key === null) return;
    const controller = new AbortController();
    const hold = (next: Read<T>) => {
      if (!controller.signal.aborted) setHeld({ key, read: next });
    };
    latest.current(controller.signal).then(
      (value) => hold({ state: 'read', value }),
      (err: unknown) => hold({ state: isWorkError(err, 'not_found') ? 'gone' : 'failed' }),
    );
    return () => controller.abort();
  }, [key, turn]);
  return held.key === key ? held.read : LOADING;
}

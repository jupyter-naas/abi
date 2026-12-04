import { create } from 'zustand';
import { getSafeStorage } from '@/lib/safe-storage';

/**
 * The folder archives this browser asked for and has not yet said the end of
 * (#1786 S2). Kept in the browser's storage, so a reload, or leaving Files, does not
 * lose them: the workspace shell watches them while any is listed and says when each
 * is ready or failed. In a view nothing is kept (the storage is memory there).
 *
 * `attended`: the jobs a dialog is showing right now, in memory only. The dialog says
 * how they end, not a toast.
 */
export const WATCHED_ARCHIVES_KEY = 'nexus-archive-jobs-watched';

interface ArchiveJobsState {
  watched: string[];
  attended: string[];
  watch: (id: string) => void;
  unwatch: (id: string) => void;
  attend: (id: string) => void;
  release: (id: string) => void;
}

export function readWatched(raw: string | null): string[] {
  if (!raw) return [];
  try {
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((id): id is string => typeof id === 'string').slice(-20) : [];
  } catch {
    return [];
  }
}

function load(): string[] {
  if (typeof window === 'undefined') return [];
  return readWatched(getSafeStorage().getItem(WATCHED_ARCHIVES_KEY));
}

function save(watched: string[]): void {
  if (typeof window === 'undefined') return;
  const storage = getSafeStorage();
  if (watched.length === 0) storage.removeItem(WATCHED_ARCHIVES_KEY);
  else storage.setItem(WATCHED_ARCHIVES_KEY, JSON.stringify(watched));
}

export const useArchiveJobsStore = create<ArchiveJobsState>((set, get) => ({
  watched: load(),
  attended: [],
  watch: (id) => {
    if (get().watched.includes(id)) return;
    const watched = [...get().watched, id];
    save(watched);
    set({ watched });
  },
  unwatch: (id) => {
    if (!get().watched.includes(id)) return;
    const watched = get().watched.filter((known) => known !== id);
    save(watched);
    set({ watched });
  },
  attend: (id) => {
    if (!get().attended.includes(id)) set({ attended: [...get().attended, id] });
  },
  release: (id) => set({ attended: get().attended.filter((known) => known !== id) }),
}));

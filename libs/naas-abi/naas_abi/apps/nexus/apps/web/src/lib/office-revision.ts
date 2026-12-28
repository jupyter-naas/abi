/**
 * The revision an office editor (Documents, Sheets) works on, and the conflict of a save (#1301).
 *
 * The server saves only on the revision the content was read at (`base`), and answers 409 when the
 * content changed since. The editor then keeps the unsaved draft and stops saving until the person
 * loads the latest version or saves theirs over it.
 */

/** A write refused because someone else (a colleague, the agent) saved first. */
export class OfficeConflictError extends Error {
  constructor(
    message: string,
    /** The revision saved now. */
    readonly current: string,
  ) {
    super(message);
  }
}

/** The conflict a failed write's answer tells of, else null. */
export function officeConflict(status: number, detail: unknown): OfficeConflictError | null {
  if (status !== 409 || !detail || typeof detail !== 'object') return null;
  const { conflict, base, message } = detail as { conflict?: unknown; base?: unknown; message?: unknown };
  if (!conflict || typeof base !== 'string') return null;
  return new OfficeConflictError(typeof message === 'string' ? message : '', base);
}

export interface OfficeRevision {
  /** What the next write names as its `base`. */
  base(): string;
  /** The content on screen is the server's at `revision` (a load, a change made by the server). */
  load(revision: string): void;
  /** Call when a save starts, and the result with its commit: ignored if a load came in between. */
  saving(): (revision: string | undefined) => void;
  /** Take a write's error: true when it is a conflict, which then holds until `load` or `keepMine`. */
  refused(error: unknown): boolean;
  inConflict(): boolean;
  /** Save over the version saved now: the next write starts from it. */
  keepMine(): void;
}

export function createOfficeRevision(onConflict: (conflict: boolean) => void = () => {}): OfficeRevision {
  let base = '';
  let loads = 0;
  let current: string | null = null;

  const settle = (next: string | null) => {
    current = next;
    onConflict(next !== null);
  };

  return {
    base: () => base,
    load(revision) {
      base = revision;
      loads += 1;
      settle(null);
    },
    saving() {
      const started = loads;
      return (revision) => {
        if (revision && loads === started) base = revision;
      };
    },
    refused(error) {
      if (!(error instanceof OfficeConflictError)) return false;
      settle(error.current);
      return true;
    },
    inConflict: () => current !== null,
    keepMine() {
      if (current === null) return;
      base = current;
      settle(null);
    },
  };
}

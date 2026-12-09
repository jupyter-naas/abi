'use client';

/**
 * The editor of one text field of a task (its title, its description): a draft, the edit count
 * it started from, and the stale-edit flow of `lib/work/text-edit.ts` (a 409 keeps the draft and
 * shows the stored text; keep mine or take theirs).
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { WorkApi } from '@/lib/work/api';
import { editBase, keepMine, saveText, takeTheirs, type TextField, type TextSave } from '@/lib/work/text-edit';
import type { Task } from '@/lib/work/types';

export type StaleEdit = Extract<TextSave, { kind: 'stale' }>;

export interface TextEdit {
  editing: boolean;
  draft: string;
  setDraft: (text: string) => void;
  saving: boolean;
  /** The edit was refused as stale: the stored task, until keep mine or take theirs. */
  stale: StaleEdit | null;
  start: () => void;
  cancel: () => void;
  /** Save the draft. Resolves true when it was saved. */
  save: () => Promise<boolean>;
  keepMine: () => Promise<boolean>;
  takeTheirs: () => void;
}

export function useTextEdit(
  api: Pick<WorkApi, 'updateTask' | 'task'> | null,
  task: Task | null,
  field: TextField,
  {
    onSaved,
    onError,
  }: {
    /** The task the save gave back. */
    onSaved: (task: Task) => void;
    /** Any refusal but a stale edit. */
    onError: (error: unknown) => void;
  },
): TextEdit {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const [base, setBase] = useState(0);
  const [saving, setSaving] = useState(false);
  const [stale, setStale] = useState<StaleEdit | null>(null);
  const latest = useRef({ onSaved, onError });
  latest.current = { onSaved, onError };
  const taskId = task?.id ?? null;

  // Another task: no draft of the last one stays.
  useEffect(() => {
    setEditing(false);
    setDraft('');
    setStale(null);
  }, [taskId]);

  const start = useCallback(() => {
    if (!task) return;
    setDraft(task[field]);
    setBase(editBase(task, field));
    setStale(null);
    setEditing(true);
  }, [field, task]);

  const cancel = useCallback(() => {
    setEditing(false);
    setStale(null);
  }, []);

  const finish = useCallback(async (run: () => Promise<TextSave>): Promise<boolean> => {
    setSaving(true);
    try {
      const outcome = await run();
      if (outcome.kind === 'stale') {
        setStale(outcome);
        return false;
      }
      setStale(null);
      setEditing(false);
      latest.current.onSaved(outcome.task);
      return true;
    } catch (error) {
      latest.current.onError(error);
      return false;
    } finally {
      setSaving(false);
    }
  }, []);

  const save = useCallback(() => {
    if (!api || taskId === null) return Promise.resolve(false);
    return finish(() => saveText(api, taskId, field, draft, base));
  }, [api, base, draft, field, finish, taskId]);

  const keep = useCallback(() => {
    if (!api || taskId === null || !stale) return Promise.resolve(false);
    return finish(() => keepMine(api, taskId, field, draft, stale));
  }, [api, draft, field, finish, stale, taskId]);

  const take = useCallback(() => {
    if (!stale) return;
    const theirs = takeTheirs(field, stale);
    setDraft(theirs.text);
    setBase(theirs.base);
    setStale(null);
    setEditing(false);
    latest.current.onSaved(stale.stored);
  }, [field, stale]);

  return { editing, draft, setDraft, saving, stale, start, cancel, save, keepMine: keep, takeTheirs: take };
}

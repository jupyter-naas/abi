'use client';

/**
 * The tasks this task comes after, with their column: add one (search the workspace's tasks)
 * and remove one. At most ten.
 */
import { useEffect, useId, useRef, useState } from 'react';
import { Link2, Plus, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { columnOf } from '@/lib/work/board-model';
import { afterCandidates, MAX_COMES_AFTER } from '@/lib/work/task-panel';
import { may, type Task, type WorkflowDefinition } from '@/lib/work/types';
import type { PanelState } from './panel-state';

export function TaskComesAfter({
  panel,
  definitionOf,
}: {
  panel: PanelState;
  definitionOf: (task: Task) => WorkflowDefinition | null;
}) {
  const { api, task, detail, allowed, tasks, needTasks } = panel;
  const links = detail.links;
  const canLink = may(allowed, 'LinkTasks') && task.parent_id === null;
  const [picking, setPicking] = useState(false);
  const [q, setQ] = useState('');
  const [busy, setBusy] = useState<number | null>(null);
  // One write at a time: a second Enter before the first answer sends nothing (`busy` is a render late).
  const writing = useRef(false);
  const searchId = useId();

  useEffect(() => {
    if (links.length > 0 || picking) needTasks();
  }, [links.length, needTasks, picking]);

  const full = links.length >= MAX_COMES_AFTER;
  const candidates = picking && tasks ? afterCandidates(tasks.values(), task, links, q) : [];

  const link = async (otherId: number) => {
    if (writing.current) return;
    writing.current = true;
    setBusy(otherId);
    try {
      await api.linkTasks(task.id, otherId);
      setQ('');
      setPicking(false);
      panel.done();
    } catch (error) {
      panel.report(error, 'The link was not added');
    } finally {
      writing.current = false;
      setBusy(null);
    }
  };

  const unlink = async (otherId: number) => {
    if (writing.current) return;
    writing.current = true;
    setBusy(otherId);
    try {
      await api.unlinkTasks(task.id, otherId);
      panel.done();
    } catch (error) {
      panel.report(error, 'The link was not removed');
    } finally {
      writing.current = false;
      setBusy(null);
    }
  };

  if (links.length === 0 && !canLink) return null;
  return (
    <section className="work-panel-section" aria-labelledby="work-panel-after">
      <h2 id="work-panel-after" className="work-panel-section-title">
        Comes after {links.length > 0 && <span className="work-panel-count">{links.length}</span>}
      </h2>
      {links.length === 0 ? (
        <p className="work-panel-none">It comes after no task.</p>
      ) : (
        <ul className="work-panel-rows" aria-label="Comes after">
          {links.map((item) => {
            const other = tasks?.get(item.other_id) ?? null;
            const column = other ? columnOf(definitionOf(other), other.stage)?.label ?? other.stage : null;
            return (
              <li key={item.other_id} className="work-panel-link" data-testid="work-after">
                <button
                  type="button"
                  className="work-panel-row"
                  disabled={item.title === null}
                  onClick={() => panel.onOpen(item.other_id)}
                >
                  <Link2 size={12} aria-hidden="true" />
                  <span className="work-panel-row-id">#{item.other_id}</span>
                  <span className="work-panel-row-title">{item.title ?? 'A task you may not see'}</span>
                  {item.project && <span className="work-panel-row-meta">{item.project}</span>}
                  {column && <span className="work-panel-row-meta">{column}</span>}
                </button>
                {canLink && (
                  <Button
                    size="icon"
                    variant="ghost"
                    aria-label={`Remove the link to #${item.other_id}`}
                    disabled={busy === item.other_id}
                    onClick={() => void unlink(item.other_id)}
                  >
                    <X size={14} aria-hidden="true" />
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {canLink && !picking && (
        <div className="work-panel-actions">
          <Button size="sm" variant="secondary" disabled={full} onClick={() => setPicking(true)} data-testid="work-after-add">
            <Plus size={12} aria-hidden="true" />
            Add a task it comes after
          </Button>
          {full && <span className="work-panel-hint">A task comes after {MAX_COMES_AFTER} tasks at most.</span>}
        </div>
      )}
      {canLink && picking && (
        <div className="work-panel-picker">
          <label htmlFor={searchId} className="sr-only">
            Search the tasks of the workspace
          </label>
          <div className="work-panel-picker-bar">
            <Input
              id={searchId}
              autoFocus
              placeholder="Search by title or #number"
              value={q}
              onChange={(event) => setQ(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Escape') {
                  event.stopPropagation();
                  setPicking(false);
                } else if (event.key === 'Enter') {
                  event.preventDefault();
                  if (busy === null && candidates[0]) void link(candidates[0].id);
                }
              }}
              data-testid="work-after-search"
            />
            <Button size="sm" variant="ghost" onClick={() => setPicking(false)}>
              Cancel
            </Button>
          </div>
          {!tasks ? (
            <p className="work-panel-none">Loading the tasks…</p>
          ) : candidates.length === 0 ? (
            <p className="work-panel-none">No task matches.</p>
          ) : (
            <ul className="work-panel-rows" aria-label="Tasks it may come after">
              {candidates.map((other) => (
                <li key={other.id}>
                  <button
                    type="button"
                    className="work-panel-row"
                    disabled={busy !== null}
                    onClick={() => void link(other.id)}
                    data-testid="work-after-candidate"
                  >
                    <span className="work-panel-row-id">#{other.id}</span>
                    <span className="work-panel-row-title">{other.title}</span>
                    <span className="work-panel-row-meta">
                      {columnOf(definitionOf(other), other.stage)?.label ?? other.stage}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}

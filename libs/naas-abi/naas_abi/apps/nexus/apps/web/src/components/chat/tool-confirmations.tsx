'use client';

import { useState } from 'react';
import { Check, Loader2, ShieldAlert, X } from 'lucide-react';

import { cn } from '@/lib/utils';

import { argumentLines, type ToolConfirmation } from './tool-confirmation-model';

const STATE_TEXT: Record<ToolConfirmation['state'], string> = {
  pending: 'Waiting for your approval',
  sending: 'Sending your answer…',
  running: 'Approved: running…',
  unknown: 'Unknown',
  done: 'Approved and done',
  failed: 'Approved, but it failed',
  declined: 'Declined: nothing was done',
  expired: 'Expired: nothing was done',
};

/**
 * The tool calls the agent asked the user to confirm in this conversation:
 * what will happen, its arguments, and Approve / Decline. Nothing runs until
 * the user approves.
 */
export function ToolConfirmations({
  items,
  onAnswer,
}: {
  items: ToolConfirmation[];
  onAnswer: (id: string, approve: boolean) => void;
}) {
  if (items.length === 0) return null;
  return (
    <div className="flex flex-col gap-2" data-testid="tool-confirmations">
      {items.map((item) => (
        <ToolConfirmationCard key={item.id} item={item} onAnswer={onAnswer} />
      ))}
    </div>
  );
}

function ToolConfirmationCard({
  item,
  onAnswer,
}: {
  item: ToolConfirmation;
  onAnswer: (id: string, approve: boolean) => void;
}) {
  const [open, setOpen] = useState(false);
  const lines = argumentLines(item.arguments);
  const pending = item.state === 'pending';
  return (
    <div
      role="group"
      aria-label="Action waiting for your approval"
      className={cn(
        'rounded-lg border px-3 py-2 text-sm',
        pending || item.state === 'unknown'
          ? 'border-amber-500/60 bg-amber-500/5'
          : 'border-border bg-muted/40',
      )}
    >
      <div className="flex items-start gap-2">
        <ShieldAlert size={16} className="mt-0.5 shrink-0 text-amber-600" aria-hidden />
        <div className="min-w-0 flex-1">
          <div className="font-medium break-words">{item.summary || item.tool}</div>
          <div className="text-xs text-muted-foreground">
            {item.tool} · {STATE_TEXT[item.state]}
            {item.detail ? `: ${item.detail}` : ''}
          </div>
          {lines.length > 0 && (
            <button
              type="button"
              className="mt-1 text-xs text-muted-foreground underline"
              onClick={() => setOpen((v) => !v)}
            >
              {open ? 'Hide details' : 'Show details'}
            </button>
          )}
          {open && (
            <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap break-words rounded bg-background p-2 text-xs">
              {lines.join('\n')}
            </pre>
          )}
        </div>
      </div>
      {(pending || item.state === 'sending') && (
        <div className="mt-2 flex justify-end gap-2">
          <button
            type="button"
            disabled={!pending}
            onClick={() => onAnswer(item.id, false)}
            className="inline-flex items-center gap-1 rounded-md border px-2.5 py-1 text-xs hover:bg-muted disabled:opacity-50"
          >
            <X size={14} aria-hidden /> Decline
          </button>
          <button
            type="button"
            disabled={!pending}
            onClick={() => onAnswer(item.id, true)}
            className="inline-flex items-center gap-1 rounded-md bg-workspace-accent px-2.5 py-1 text-xs text-white hover:opacity-90 disabled:opacity-50"
          >
            {item.state === 'sending' ? (
              <Loader2 size={14} className="animate-spin" aria-hidden />
            ) : (
              <Check size={14} aria-hidden />
            )}
            Approve
          </button>
        </div>
      )}
    </div>
  );
}

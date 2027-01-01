/** What the agent wrote for a step: its files, its input, and the change it plans. */
import { useTranslations } from 'next-intl';
import type { ToolStep } from '@/lib/agent-sessions/reducer';
import { DiffView } from './diff-view';
import { Fold } from '@/components/ui/fold';

export function json(value: unknown): string {
  if (typeof value === 'string') return value;
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

/** The files and the input of a step. */
export function StepInput({ step }: { step: ToolStep }) {
  const t = useTranslations('agentSessions.timeline');
  return (
    <>
      {step.locations.length > 0 && (
        <ul className="agent-session-tool-locations" dir="ltr">
          {step.locations.map((place, index) => (
            <li key={index}>
              {place.path}
              {place.line != null ? `:${place.line}` : ''}
            </li>
          ))}
        </ul>
      )}
      {step.input != null && (
        <>
          <p className="agent-session-tool-label">{t('input')}</p>
          <pre className="agent-session-pre" dir="ltr">
            {json(step.input)}
          </pre>
        </>
      )}
    </>
  );
}

/** More changes than these start closed, so that the answers stay near. */
const OPEN_CHANGES = 3;

/** The card of a command says its command and its reason; the fold is for an input that has more. */
const SAID = new Set(['command', 'description']);
function hasMore({ input, locations }: ToolStep, runs: boolean): boolean {
  if (locations.length > 0) return true;
  if (input === null || input === undefined || input === '') return false;
  if (typeof input !== 'object') return true;
  return Object.keys(input).some((key) => !runs || !SAID.has(key));
}

/**
 * The step behind a permission, for the person who decides. All of it is what the agent wrote, and the
 * page says so: the request itself, above it, is the title that the agent's program gave.
 */
export function AskedStep({ step, runs }: { step: ToolStep; runs: boolean }) {
  const t = useTranslations('agentSessions.requests');
  return (
    <>
      {step.diffs.length > 0 && (
        <div data-testid="agent-session-asked-change">
          <p className="agent-session-tool-label">{t('change')}</p>
          {step.diffs.map((change, index) => (
            <DiffView key={change.seq} change={change} defaultOpen={index < OPEN_CHANGES} />
          ))}
        </div>
      )}
      {hasMore(step, runs) && (
        <Fold data-testid="agent-session-asked-step" summary={t('written')}>
          <p className="agent-session-note">{t('writtenNote')}</p>
          <StepInput step={step} />
        </Fold>
      )}
    </>
  );
}

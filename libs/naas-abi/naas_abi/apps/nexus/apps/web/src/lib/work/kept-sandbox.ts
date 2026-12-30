/**
 * What the task page says of the sandboxes that stay (`TaskDetail.kept`): why, and what takes them
 * away. No React; `KeptSandboxNotice` shows it.
 */
import { msg, translate, type Message } from '@/i18n/message';
import type { KeptSandbox } from './types';

const WHY: Record<string, Message> = {
  only_copy: msg('work.kept.only_copy'),
  unpushed: msg('work.kept.unpushed'),
  unread: msg('work.kept.unread'),
  landing: msg('work.kept.landing'),
  failed: msg('work.kept.failed'),
  conflict: msg('work.kept.conflict'),
  not_landed: msg('work.kept.not_landed'),
  in_work: msg('work.kept.in_work'),
};
/** What a landing that is on its way, or not made yet, holds: nothing is wrong. */
const CALM: ReadonlySet<string> = new Set(['landing', 'not_landed', 'in_work']);

export interface KeptWords {
  tone: 'info' | 'warning';
  /** One sentence for each reason, whatever the number of sandboxes. */
  lines: string[];
  /** The person of one of them left the workspace: an administrator can take the work over. */
  personLeft: boolean;
  taking: boolean;
  refused: string | null;
}

/** `nothing`: the task finished with nothing to land, as its project names no repository. Null: no sandbox stays. */
export function keptWords(kept: readonly KeptSandbox[], nothing: boolean): KeptWords | null {
  if (kept.length === 0 && !nothing) return null;
  const personLeft = kept.some((k) => k.left);
  const whys = [...new Set(kept.map((k) => k.why))].filter((why) => !(nothing && why === 'only_copy'));
  const lines = whys.map((why) => translate((why !== null && WHY[why]) || msg('work.kept.other')));
  if (nothing) {
    lines.unshift(translate(msg('work.landing.nothingToLand')));
    if (kept.some((k) => k.why === 'only_copy')) lines[0] += ` ${translate(msg('work.kept.nothingToLand'))}`;
  }
  if (personLeft) lines.push(translate(msg('work.kept.left')));
  return {
    tone: nothing || personLeft || whys.some((why) => why === null || !CALM.has(why)) ? 'warning' : 'info',
    lines,
    personLeft,
    taking: kept.some((k) => k.taking),
    refused: kept.find((k) => k.refused !== null)?.refused ?? null,
  };
}

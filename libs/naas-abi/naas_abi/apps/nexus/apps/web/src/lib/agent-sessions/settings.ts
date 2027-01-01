/**
 * What a session's agent works with, in words: its program, its model and its effort. The
 * API gives the value that was asked for and the one that the program reports; a value that
 * was only asked for is never written as the real one.
 */
import { msg, translate } from '@/i18n/message';
import type { AgentSettings, AgentValue } from './types';

export const UNKNOWN: AgentValue = { asked: null, value: null, source: null, refused: false };

const capital = (word: string): string => word.charAt(0).toUpperCase() + word.slice(1);

const ALIASES = new Set(['sonnet', 'opus', 'haiku', 'fable']);

/**
 * A model's id as people say it: `anthropic/claude-sonnet-5-5` → "Sonnet 5.5". Another
 * maker's id stays as it is, without its provider: `openai/gpt-6.2-sol` → "gpt-6.2-sol".
 */
export function modelLabel(id: string): string {
  const name = id.slice(id.lastIndexOf('/') + 1).replace(/\[[^\]]*\]$/, '');
  if (ALIASES.has(name)) return capital(name);
  const undated = name.replace(/-\d{8}$/, '');
  const current = /^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-([a-z][a-z-]*))?$/.exec(undated);
  if (current) {
    const [, family, major, minor, variant] = current;
    return `${capital(family)} ${major}${minor ? `.${minor}` : ''}${variant ? ` ${variant}` : ''}`;
  }
  const older = /^claude-(\d+)(?:-(\d{1,2}))?-([a-z]+)$/.exec(undated);
  if (older) return `${capital(older[3])} ${older[1]}${older[2] ? `.${older[2]}` : ''}`;
  return name || id;
}

/** An effort is the program's own word: `high` → "High". */
export const effortLabel = capital;

/** The model in words: "Sonnet 5", "Sonnet 5.5 (asked for Sonnet 5)", "asked for Sonnet 5". */
export function modelWords(model: AgentValue): string {
  const asked = model.asked ? modelLabel(model.asked) : null;
  if (!model.value) {
    return asked
      ? translate(msg('agentSessions.settings.askedFor', { asked }))
      : translate(msg('agentSessions.settings.modelNotReported'));
  }
  const value = modelLabel(model.value);
  return asked && asked !== value ? translate(msg('agentSessions.settings.valueAsked', { value, asked })) : value;
}

/** The effort in words: "High", "High (Max was refused)", "effort not reported". */
export function effortWords(effort: AgentValue): string {
  const asked = effort.asked ? effortLabel(effort.asked) : null;
  const value = effort.value ? effortLabel(effort.value) : null;
  if (asked && effort.refused && value !== asked) {
    const now = value ?? translate(msg('agentSessions.settings.effortNotReported'));
    return translate(msg('agentSessions.settings.valueRefused', { value: now, asked }));
  }
  if (!value) {
    return asked
      ? translate(msg('agentSessions.settings.askedFor', { asked }))
      : translate(msg('agentSessions.settings.effortNotReported'));
  }
  return asked && asked !== value ? translate(msg('agentSessions.settings.valueAsked', { value, asked })) : value;
}

/** The whole line: "Claude Code · Sonnet 5 · High". `null`: nothing is known of its agent. */
export function settingsWords(settings: AgentSettings | null): string {
  return [settings?.program, modelWords(settings?.model ?? UNKNOWN), effortWords(settings?.effort ?? UNKNOWN)]
    .filter(Boolean)
    .join(' · ');
}

/** What a recipe asks for, while its agent's session cannot be read: nothing of it is real. */
export function askedSettings(program: string, model: string | null, effort: string | null): AgentSettings {
  const asked = (value: string | null): AgentValue => ({
    asked: value,
    value: null,
    source: value ? 'asked' : null,
    refused: false,
  });
  return { program, model: asked(model), effort: asked(effort) };
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === 'object' && !Array.isArray(value);

function readValue(given: unknown): AgentValue {
  if (!isRecord(given)) return UNKNOWN;
  const text = (value: unknown) => (typeof value === 'string' && value ? value : null);
  const source = given.source;
  return {
    asked: text(given.asked),
    value: text(given.value),
    source: source === 'used' || source === 'option' || source === 'asked' ? source : null,
    refused: given.refused === true,
  };
}

/** The data of an `agent_settings` event. */
export function readSettings(data: Record<string, unknown>): AgentSettings {
  return {
    program: typeof data.program === 'string' ? data.program : '',
    model: readValue(data.model),
    effort: readValue(data.effort),
  };
}

/** The real values seen last, to know what a new report changes. */
export interface SeenSettings {
  /** The model by the program's option, and by its answers since that option. */
  option: string | null;
  used: string | null;
  effort: string | null;
}

export const NOTHING_SEEN: SeenSettings = { option: null, used: null, effort: null };

/**
 * What a report changes for a reader (null: nothing). A first report is no change. Neither is
 * the first answer after an option: it only says the option's model more exactly ("haiku",
 * then `claude-haiku-5-5`).
 */
export function settingsChange(
  seen: SeenSettings,
  settings: AgentSettings,
): { seen: SeenSettings; model: string | null; effort: string | null } {
  const next = { ...seen };
  let model: string | null = null;
  const value = settings.model.value;
  if (value) {
    const byOption = settings.model.source === 'option';
    const before = byOption ? (seen.option ?? seen.used) : seen.used;
    if (before && modelLabel(before) !== modelLabel(value)) model = value;
    if (byOption) {
      next.option = value;
      if (model) next.used = null;
    } else {
      next.used = value;
    }
  }
  const effort = settings.effort.value;
  if (effort) next.effort = effort;
  return { seen: next, model, effort: effort && seen.effort && seen.effort !== effort ? effort : null };
}

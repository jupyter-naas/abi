import type { EmptyStateText } from './slides-empty-state';

/** Documents pane empty-state copy. Names the bound agent, never a guessed template. */
export function sectionsEmptyStateCopy(
  opts: {
    firstName?: string | null;
    agentName?: string | null;
    templateName?: string | null;
  },
  t: EmptyStateText,
): string {
  const first = (opts.firstName || '').trim();
  const greeting = first ? t('greetingNamed', { name: first }) : t('greeting');
  const agent = (opts.agentName || '').trim();
  const who = agent ? t('whoAmI', { agent }) : '';
  const template = (opts.templateName || '').trim();
  const about = template ? t('documents.about', { template }) : '';
  return [greeting, who, about, t('documents.ask')].filter(Boolean).join(' ');
}

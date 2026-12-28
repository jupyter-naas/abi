import type { useTranslations } from 'next-intl';

/** The empty-state sentences of the chat (`chat.emptyState`), in the page's language. */
export type EmptyStateText = ReturnType<typeof useTranslations<'chat.emptyState'>>;

/** Slides pane empty-state copy. Names the bound agent, never a guessed template. */
export function slidesEmptyStateCopy(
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
  const about = template ? t('slides.about', { template }) : '';
  return [greeting, who, about, t('slides.ask')].filter(Boolean).join(' ');
}

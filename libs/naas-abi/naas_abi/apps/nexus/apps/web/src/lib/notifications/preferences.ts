/**
 * Account › Notifications: the Email and Push switches of each category. Save stays
 * faded until a switch differs from what was last loaded or saved; the server's
 * answer to a save becomes the new saved state.
 */
import { msg, type Message } from '@/i18n/message';
import { authFetch } from '@/stores/auth';
import { savePreferences, type CategoryPreference, type Fetcher, type NotificationCategory } from './api';

export const CATEGORY_DESCRIPTIONS: Record<NotificationCategory, Message> = {
  needs_you: msg('account.notifications.categories.needs_you'),
  agent_finished: msg('account.notifications.categories.agent_finished'),
  mentions: msg('account.notifications.categories.mentions'),
  security: msg('account.notifications.categories.security'),
};

export type Channel = 'email' | 'push';

export type PreferencesForm = {
  /** What the server holds. */
  saved: CategoryPreference[];
  /** What the switches show. */
  draft: CategoryPreference[];
};

export function loadedForm(categories: CategoryPreference[]): PreferencesForm {
  return { saved: categories, draft: categories };
}

export function toggled(form: PreferencesForm, id: NotificationCategory, channel: Channel): PreferencesForm {
  return {
    ...form,
    draft: form.draft.map((category) => (category.id === id ? { ...category, [channel]: !category[channel] } : category)),
  };
}

/** A switch differs from the saved state. */
export function isDirty(form: PreferencesForm): boolean {
  return form.draft.some((category) => {
    const saved = form.saved.find((s) => s.id === category.id);
    return !saved || saved.email !== category.email || saved.push !== category.push;
  });
}

/** Save the switches; the answer is both the saved state and what the switches show. */
export async function saveForm(form: PreferencesForm, fetcher: Fetcher = authFetch): Promise<PreferencesForm> {
  return loadedForm(await savePreferences(form.draft, fetcher));
}

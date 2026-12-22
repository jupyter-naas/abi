import { UserError, type Message, type Text } from '@/i18n/message';

/**
 * Errors of an office editor page (Documents, Sheets, Slides): what the API said is shown as it is
 * (D6); when it said nothing, the page's own message of the catalog.
 */
export function officeApiError(said: string, fallback: Message): Error {
  return said ? new Error(said) : new UserError(fallback);
}

/** What to show of a thrown error: a `UserError`'s message, else the error's own words. */
export function officeErrorText(error: unknown): Text {
  if (error instanceof UserError) return error.text;
  return error instanceof Error ? error.message : String(error);
}

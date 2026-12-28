import type { RenderLocale } from './config';
import type { CatalogMessages } from './messages';

// Keys are typed from `messages/en.json`: a key that is not in the catalog fails `pnpm typecheck`.
declare module 'next-intl' {
  interface AppConfig {
    Locale: RenderLocale;
    Messages: CatalogMessages;
  }
}

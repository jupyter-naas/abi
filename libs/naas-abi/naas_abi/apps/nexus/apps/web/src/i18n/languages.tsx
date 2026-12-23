'use client';

import { createContext, useContext, type ReactNode } from 'react';
import { CATALOG_LANGUAGES, type Language } from './config';

const LanguagesContext = createContext<readonly Language[]>(CATALOG_LANGUAGES);

/**
 * The languages a person, a workspace or an organization may choose: the catalogs', then those an
 * administrator added (Platform settings › Language). The root layout reads them for the page.
 */
export function useLanguages(): readonly Language[] {
  return useContext(LanguagesContext);
}

export function LanguagesProvider({ languages, children }: { languages: readonly Language[]; children: ReactNode }) {
  return <LanguagesContext.Provider value={languages}>{children}</LanguagesContext.Provider>;
}

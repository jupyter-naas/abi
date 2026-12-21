import { createFormatter, createTranslator } from 'next-intl';
import { TEST_CATALOGS, type TestLocale } from '@/i18n/testing';
import type { DatasetsFormat, DatasetsFormatT } from './datasets-format';

/** Datasets' formatter and words as a page in `locale` has them (UTC), for pure tests. */
export function testDatasetsFormat(locale: TestLocale = 'en'): DatasetsFormat {
  return {
    format: createFormatter({ locale, timeZone: 'UTC' }),
    t: createTranslator({ locale, messages: TEST_CATALOGS[locale], namespace: 'datasets.format' }) as unknown as DatasetsFormatT,
  };
}

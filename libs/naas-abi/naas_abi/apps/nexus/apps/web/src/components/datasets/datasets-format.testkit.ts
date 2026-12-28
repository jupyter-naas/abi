import { testFormatter, testTranslator, type TestLocale } from '@/i18n/testing';
import type { DatasetsFormat, DatasetsFormatT } from './datasets-format';

/** Datasets' formatter and words as a page in `locale` has them (UTC), for pure tests. */
export function testDatasetsFormat(locale: TestLocale = 'en'): DatasetsFormat {
  return {
    format: testFormatter(locale),
    t: testTranslator(locale, 'datasets.format') as unknown as DatasetsFormatT,
  };
}

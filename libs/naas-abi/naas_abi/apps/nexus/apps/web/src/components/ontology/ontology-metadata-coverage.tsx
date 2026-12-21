'use client';

import { useFormatter, useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { ontologyMetadataCoverage, type OntologyKindFigure } from '@/lib/ontology-page';

/** Three metadata visuals: global average and one completion bar per kind. */
export function OntologyMetadataCoverage({ figures }: { figures: OntologyKindFigure[] }) {
  const t = useTranslations('ontology.metadataCoverage');
  const text = useText();
  const format = useFormatter();
  const formatRatio = (ratio: number | null) =>
    ratio === null ? '—' : format.number(ratio, { style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 1 });
  const cards = ontologyMetadataCoverage(figures);
  return (
    <section className="ontology-metadata-coverage" aria-label={t('label')}>
      {cards.map((card) => (
        <div key={card.key} className="ontology-metadata-card">
          <div className="ontology-metadata-card-head">
            <span className="ontology-viz-title" title={text(card.definition)}>
              {card.label}
            </span>
            <span className="ontology-metadata-avg" title={t('averageTitle')}>
              {formatRatio(card.average)}
            </span>
          </div>
          <ul className="ontology-metadata-kind-bars">
            {card.byKind.map((row) => (
              <li key={row.label.key}>
                <div className="ontology-metadata-kind-head">
                  <span className="ontology-metadata-kind-name">{text(row.label)}</span>
                  <span className="ontology-metadata-kind-pct">{formatRatio(row.ratio)}</span>
                </div>
                <div
                  className="ontology-metadata-bar"
                  role="progressbar"
                  aria-label={t('barLabel', { metadata: card.label, kind: text(row.label) })}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={row.ratio === null ? undefined : Math.round(row.ratio * 100)}
                >
                  <div
                    className="ontology-metadata-bar-fill"
                    style={{ width: row.ratio === null ? '0%' : `${Math.round(row.ratio * 100)}%` }}
                  />
                </div>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </section>
  );
}
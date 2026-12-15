'use client';

import { ontologyMetadataCoverage, type OntologyKindFigure } from '@/lib/ontology-page';

const formatRatio = (ratio: number | null) =>
  ratio === null ? '—' : ratio.toLocaleString(undefined, { style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 1 });

/** Three metadata visuals: global average and one completion bar per kind. */
export function OntologyMetadataCoverage({ figures }: { figures: OntologyKindFigure[] }) {
  const cards = ontologyMetadataCoverage(figures);
  return (
    <section className="ontology-metadata-coverage" aria-label="Metadata coverage">
      {cards.map((card) => (
        <div key={card.key} className="ontology-metadata-card">
          <div className="ontology-metadata-card-head">
            <span className="ontology-viz-title" title={card.definition}>
              {card.label}
            </span>
            <span className="ontology-metadata-avg" title="Average across all declared types in this ontology">
              {formatRatio(card.average)}
            </span>
          </div>
          <ul className="ontology-metadata-kind-bars">
            {card.byKind.map((row) => (
              <li key={row.label}>
                <div className="ontology-metadata-kind-head">
                  <span className="ontology-metadata-kind-name">{row.label}</span>
                  <span className="ontology-metadata-kind-pct">{formatRatio(row.ratio)}</span>
                </div>
                <div
                  className="ontology-metadata-bar"
                  role="progressbar"
                  aria-label={`${card.label} on ${row.label}`}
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
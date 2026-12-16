'use client';

/** A filter section's title, with "Select all | Deselect all" under it: every choice of the section on or off at once. */
export function FacetHead({ title, onAll, onNone, all, none }: { title: string; onAll: () => void; onNone: () => void; all: boolean; none: boolean }) {
  return (
    <div className="graph-facet-head">
      <h4>{title}</h4>
      <span className="graph-facet-toggle">
        <button type="button" onClick={onAll} disabled={all}>
          Select all
        </button>
        <span aria-hidden>|</span>
        <button type="button" onClick={onNone} disabled={none}>
          Deselect all
        </button>
      </span>
    </div>
  );
}

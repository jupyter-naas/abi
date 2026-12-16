'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowRight, Search } from 'lucide-react';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import {
  BUCKET_DETAIL_PAGE,
  bfoBucketSubclassChain,
  classesInBfoBucket,
  ontologyClassBfoBucketBars,
  filterOntologyGapItems,
  ontologyGapItems,
  ontologyGapReasonCounts,
  ontologyGapReasonLabel,
  ONTOLOGY_GAP_QUICK_FILTERS,
  searchBucketClasses,
  type ClassBfoBucketBar,
  type OntologyGapReason,
} from '@/lib/ontology-hierarchy-quality';
import { BFO_BUCKET_BY_TYPE, bfoBucketName } from '@/lib/bfo-buckets';
import { OntologyTopicIcon } from './ontology-topic-icon';

/** "Process (What)": the bucket's BFO name with the question it answers. */
const barName = (bar: { key: string; label: string }) => (BFO_BUCKET_BY_TYPE[bar.key] ? bfoBucketName(BFO_BUCKET_BY_TYPE[bar.key]) : bar.label);

const REASON_CLASS: Record<OntologyGapReason, string> = {
  label: 'is-label',
  definition: 'is-definition',
  example: 'is-example',
  bfoBucket: 'is-bfo',
};

function BfoBucketBar({ bar, onSelect }: { bar: ClassBfoBucketBar; onSelect: (bar: ClassBfoBucketBar) => void }) {
  const count = bar.count.toLocaleString();
  const pct = bar.pctOfTotal === null ? null : `${Math.round(bar.pctOfTotal * 100)}%`;
  const stat = pct === null ? count : `${count} (${pct})`;
  return (
    <li>
      <button type="button" className="ontology-bfo-bucket-row-button" onClick={() => onSelect(bar)}
        aria-label={`${barName(bar)}: ${stat} of classes. Show details`}>
        <div className="ontology-metadata-kind-head">
          <span className="ontology-metadata-kind-name ontology-bfo-bucket-title">
            <span className="ontology-bfo-bucket-swatch" style={{ backgroundColor: bar.color, borderColor: bar.border }} aria-hidden />
            {barName(bar)}
          </span>
          <span className="ontology-metadata-kind-pct">{stat}</span>
        </div>
        <div className="ontology-bfo-bucket-bar-track" aria-hidden>
          <div className="ontology-bfo-bucket-bar-fill"
            style={{ width: `${bar.share * 100}%`, backgroundColor: bar.color, borderColor: bar.border }} />
        </div>
      </button>
    </li>
  );
}

function BfoBucketDetailDialog({
  bar,
  terms,
  allTerms,
  onClose,
  onOpen,
}: {
  bar: ClassBfoBucketBar;
  terms: DictionaryTerm[];
  allTerms: DictionaryTerm[];
  onClose: () => void;
  onOpen: (term: DictionaryTerm) => void;
}) {
  const members = useMemo(() => classesInBfoBucket(terms, bar.key), [terms, bar.key]);
  const [search, setSearch] = useState('');
  const [limit, setLimit] = useState(BUCKET_DETAIL_PAGE);
  const matches = useMemo(() => searchBucketClasses(members, search), [members, search]);
  const shown = matches.slice(0, limit);
  const hasMore = matches.length > shown.length;
  const more = () => setLimit((current) => current + BUCKET_DETAIL_PAGE);
  // Scrolled to the end of the list: the next classes, as "Load more" would.
  const end = useRef<HTMLLIElement | null>(null);
  useEffect(() => {
    const element = end.current;
    if (!element || !hasMore || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) setLimit((current) => current + BUCKET_DETAIL_PAGE);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [hasMore, shown.length]);
  const noun = (count: number) => (count === 1 ? 'class' : 'classes');
  const matched = search.trim() ? ` · ${matches.length.toLocaleString()} ${matches.length === 1 ? 'match' : 'matches'}` : '';
  const listed = hasMore ? ` · ${shown.length.toLocaleString()} listed` : '';
  const countLabel = `${bar.count.toLocaleString()} ${noun(bar.count)} in this file${matched}${listed}`;
  return (
    <Dialog
      open
      size="md"
      onClose={onClose}
      title={<span className="inline-flex items-center gap-2">
        <span className="ontology-bfo-bucket-swatch mt-0.5" style={{ backgroundColor: bar.color, borderColor: bar.border }} aria-hidden />
        {barName(bar)}
      </span>}
      description={countLabel}
    >
      {members.length === 0
        ? <p className="text-muted-foreground">No classes in this bucket for this ontology file.</p>
        : <>
          <label className="ontology-bfo-bucket-detail-search">
            <Search size={14} aria-hidden="true" />
            <Input
              type="search"
              data-autofocus=""
              value={search}
              placeholder="Search the classes…"
              aria-label={`Search the classes of ${barName(bar)}`}
              onChange={(event) => { setSearch(event.target.value); setLimit(BUCKET_DETAIL_PAGE); }}
            />
          </label>
          {matches.length === 0
            ? <p className="text-muted-foreground">No class matches “{search.trim()}”.</p>
            : <ul className="ontology-bfo-bucket-detail-list" aria-label={`Classes of ${barName(bar)}`}>
              {shown.map((term) => (
                <li key={term.id}>
                  <button type="button" className="ontology-bfo-bucket-detail-row" onClick={() => { onOpen(term); onClose(); }}
                    title={term.id}>
                    <OntologyTopicIcon subject={term} className="ontology-page-row-icon" />
                    <span className="ontology-bfo-bucket-detail-text">
                      <span className="ontology-bfo-bucket-detail-name">{term.name}</span>
                      <span className="ontology-bfo-bucket-detail-sub">
                        Subclass of: {bfoBucketSubclassChain(term, allTerms)}
                      </span>
                    </span>
                  </button>
                </li>
              ))}
              {hasMore && <li ref={end} aria-hidden className="h-px" />}
            </ul>}
          {hasMore && (
            <Button variant="ghost" size="sm" className="mt-2" onClick={more}>
              Load more
            </Button>
          )}
        </>}
    </Dialog>
  );
}

/** Gaps on the left; class counts per BFO 7 bucket on the right. */
export function OntologyHierarchyQuality({
  terms,
  allTerms = terms,
  path,
  onOpen,
  onOpenNetwork,
}: {
  terms: DictionaryTerm[];
  allTerms?: DictionaryTerm[];
  path: string;
  onOpen: (term: DictionaryTerm) => void;
  onOpenNetwork: () => void;
}) {
  const gaps = useMemo(() => ontologyGapItems(terms, path), [terms, path]);
  const gapCounts = useMemo(() => ontologyGapReasonCounts(gaps), [gaps]);
  const [gapQuickFilters, setGapQuickFilters] = useState<OntologyGapReason[]>([]);
  useEffect(() => { setGapQuickFilters([]); }, [path]);
  const filteredGaps = useMemo(
    () => filterOntologyGapItems(gaps, gapQuickFilters),
    [gaps, gapQuickFilters],
  );
  const bfo = useMemo(() => ontologyClassBfoBucketBars(terms), [terms]);
  const [bucketDetail, setBucketDetail] = useState<ClassBfoBucketBar | null>(null);

  function toggleGapQuickFilter(reason: OntologyGapReason) {
    setGapQuickFilters((previous) => (
      previous.includes(reason) ? previous.filter((value) => value !== reason) : [...previous, reason]
    ));
  }

  return (
    <section className="ontology-hierarchy-quality" aria-label="Quality and BFO distribution">
      <article className="ontology-hierarchy-bfo-card" aria-labelledby="ontology-bfo-heading">
        <div className="ontology-bfo-buckets-head">
          <h2 id="ontology-bfo-heading" className="ontology-viz-title">BFO 7 buckets</h2>
          <button type="button" className="ontology-open-view" aria-label="Open Network" onClick={onOpenNetwork}>
            <ArrowRight size={12} aria-hidden />
          </button>
        </div>
        <div className="ontology-bfo-bucket-chart">
          {bfo.unknown.count > 0 && (
            <>
              <ul className="ontology-metadata-kind-bars">
                <BfoBucketBar key={bfo.unknown.key} bar={bfo.unknown} onSelect={setBucketDetail} />
              </ul>
              <hr className="ontology-bfo-bucket-divider" aria-hidden />
            </>
          )}
          <ul className="ontology-metadata-kind-bars">
            {bfo.buckets.map((bar) => <BfoBucketBar key={bar.key} bar={bar} onSelect={setBucketDetail} />)}
          </ul>
        </div>
      </article>
      <article className="ontology-hierarchy-gaps-card" aria-labelledby="ontology-gaps-heading">
        <h2 id="ontology-gaps-heading" className="ontology-viz-title">To complete</h2>
        <p className="ontology-page-section-note">Missing an rdfs:label, a skos:definition, a skos:example, or a BFO bucket (classes).</p>
        {gaps.length === 0
          ? <p className="ontology-dashboard-empty">Every declared type in this file is complete.</p>
          : <>
            <div className="ontology-hierarchy-gap-quick" role="group" aria-label="Quick access">
              {ONTOLOGY_GAP_QUICK_FILTERS.map((reason) => {
                const count = gapCounts[reason];
                const on = gapQuickFilters.includes(reason);
                return (
                  <button
                    key={reason}
                    type="button"
                    className="ontology-quick-filter"
                    aria-pressed={on}
                    disabled={count === 0 && !on}
                    onClick={() => toggleGapQuickFilter(reason)}
                  >
                    {ontologyGapReasonLabel(reason)} ({count.toLocaleString()})
                  </button>
                );
              })}
            </div>
            {filteredGaps.length === 0
              ? <p className="ontology-dashboard-empty">No term matches the selected filters.</p>
              : <ul className="ontology-hierarchy-gap-list">
            {filteredGaps.map((item) => (
              <li key={`${item.term.type}:${item.term.id}`}>
                <button type="button" className="ontology-hierarchy-gap-row" onClick={() => onOpen(item.term)}
                  title={`${item.term.name}\n${item.term.id}`}>
                  <OntologyTopicIcon subject={item.term} className="ontology-page-row-icon" />
                  <span className="ontology-hierarchy-gap-name">
                    <span className="ontology-hierarchy-gap-kind">{item.kindLabel}</span>
                    <span>{item.term.name}</span>
                  </span>
                  <span className="ontology-hierarchy-gap-reasons">
                    {item.reasons.map((reason) => (
                      <span key={reason} className={`ontology-hierarchy-gap-chip ${REASON_CLASS[reason]}`}>
                        {ontologyGapReasonLabel(reason)}
                      </span>
                    ))}
                  </span>
                </button>
              </li>
            ))}
          </ul>}
          </>}
      </article>
      {bucketDetail && <BfoBucketDetailDialog bar={bucketDetail} terms={terms} allTerms={allTerms} onClose={() => setBucketDetail(null)} onOpen={onOpen} />}
    </section>
  );
}
/** "+3 −1"; a side with no line says nothing. */
export function Counts({ additions, deletions }: { additions: number; deletions: number }) {
  return (
    <bdi dir="ltr" className="work-diff-counts">
      {(additions > 0 || deletions === 0) && <span className="work-diff-add">+{additions}</span>}
      {deletions > 0 && <span className="work-diff-del">−{deletions}</span>}
    </bdi>
  );
}

'use client';

// Branches live under the per-repo route (code/r/[owner]/[repo]/branches), with the
// repository's title and tabs; this path opens the selected repository's.
import { SelectedRepoRedirect } from '../selected-repo-redirect';

export default function BranchesRedirect() {
  return <SelectedRepoRedirect tab="branches" />;
}

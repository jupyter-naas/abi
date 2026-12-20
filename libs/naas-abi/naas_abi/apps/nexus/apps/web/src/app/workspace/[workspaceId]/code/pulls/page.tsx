'use client';

// The pull-request UI lives under the per-repo route (code/r/[owner]/[repo]/pulls) so
// URLs mirror GitHub; this path opens the selected repository's.
import { SelectedRepoRedirect } from '../selected-repo-redirect';

export default function PullsRedirect() {
  return <SelectedRepoRedirect tab="pulls" />;
}

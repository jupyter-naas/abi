import { FeatureRouteLoading } from '@/components/shell/feature-route-loading';

// Shown at once when the workspace opens another feature (#2063), until its page renders. One
// boundary here, not one per feature: Next keys it by the feature's segment, so it shows between
// features and never inside one (a chat thread, a graph tab, a folder), where a feature's own
// loading.tsx would replace its page on every move.
export default function WorkspaceFeatureLoading() {
  return <FeatureRouteLoading />;
}

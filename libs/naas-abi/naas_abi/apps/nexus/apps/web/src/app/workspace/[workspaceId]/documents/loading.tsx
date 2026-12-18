import { FeatureRouteLoading } from '@/components/shell/feature-route-loading';

// Shown at once on a click to Documents, until its page renders (#2063).
export default function DocumentsRouteLoading() {
  return <FeatureRouteLoading label="Documents" />;
}

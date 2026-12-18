import { FeatureRouteLoading } from '@/components/shell/feature-route-loading';

// Shown at once on a click to Admin, until its page renders (#2063).
export default function AdminRouteLoading() {
  return <FeatureRouteLoading label="Admin" />;
}

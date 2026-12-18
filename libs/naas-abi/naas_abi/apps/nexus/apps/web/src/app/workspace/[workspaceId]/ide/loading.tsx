import { FeatureRouteLoading } from '@/components/shell/feature-route-loading';

// Shown at once on a click to IDE, until its page renders (#2063).
export default function IdeRouteLoading() {
  return <FeatureRouteLoading label="IDE" />;
}

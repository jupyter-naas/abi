import { FeatureRouteLoading } from '@/components/shell/feature-route-loading';

// Shown at once on a click to Home, until its page renders (#2063).
export default function HomeRouteLoading() {
  return <FeatureRouteLoading label="Home" />;
}

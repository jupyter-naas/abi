import { FeatureRouteLoading } from '@/components/shell/feature-route-loading';

// Shown at once on a click to Maps, until its page renders (#2063).
export default function MapsRouteLoading() {
  return <FeatureRouteLoading label="Maps" />;
}

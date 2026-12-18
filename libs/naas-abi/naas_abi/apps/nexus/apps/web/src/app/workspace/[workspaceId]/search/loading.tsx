import { FeatureRouteLoading } from '@/components/shell/feature-route-loading';

// Shown at once on a click to Search, until its page renders (#2063).
export default function SearchRouteLoading() {
  return <FeatureRouteLoading label="Search" />;
}

import { FeatureRouteLoading } from '@/components/shell/feature-route-loading';

// Shown at once on a click to Apps, until its page renders (#2063).
export default function AppsRouteLoading() {
  return <FeatureRouteLoading label="Apps" />;
}

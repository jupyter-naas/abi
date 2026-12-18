import { FeatureRouteLoading } from '@/components/shell/feature-route-loading';

// Shown at once on a click to Code, until its page renders (#2063).
export default function CodeRouteLoading() {
  return <FeatureRouteLoading label="Code" />;
}

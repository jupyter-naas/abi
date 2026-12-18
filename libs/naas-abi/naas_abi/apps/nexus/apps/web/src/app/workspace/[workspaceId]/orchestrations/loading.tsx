import { FeatureRouteLoading } from '@/components/shell/feature-route-loading';

// Shown at once on a click to Orchestrations, until its page renders (#2063).
export default function OrchestrationsRouteLoading() {
  return <FeatureRouteLoading label="Orchestrations" />;
}

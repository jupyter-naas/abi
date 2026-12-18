import { FeatureRouteLoading } from '@/components/shell/feature-route-loading';

// Shown at once on a click to Organization, until its page renders (#2063).
export default function OrganizationRouteLoading() {
  return <FeatureRouteLoading label="Organization" />;
}

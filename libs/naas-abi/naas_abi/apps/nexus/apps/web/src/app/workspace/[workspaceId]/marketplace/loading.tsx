import { FeatureRouteLoading } from '@/components/shell/feature-route-loading';

// Shown at once on a click to Marketplace, until its page renders (#2063).
export default function MarketplaceRouteLoading() {
  return <FeatureRouteLoading label="Marketplace" />;
}

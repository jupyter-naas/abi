import { FeatureRouteLoading } from '@/components/shell/feature-route-loading';

// Shown at once on a click to Sheets, until its page renders (#2063).
export default function SheetsRouteLoading() {
  return <FeatureRouteLoading label="Sheets" />;
}

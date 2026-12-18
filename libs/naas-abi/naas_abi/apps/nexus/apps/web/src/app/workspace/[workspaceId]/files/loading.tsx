import { FeatureRouteLoading } from '@/components/shell/feature-route-loading';

// Shown at once on a click to Files, until its page renders (#2063).
export default function FilesRouteLoading() {
  return <FeatureRouteLoading label="Files" />;
}

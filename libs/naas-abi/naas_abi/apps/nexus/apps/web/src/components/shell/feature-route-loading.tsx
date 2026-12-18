import { Loading } from '@/components/ui/spinner';

/**
 * What a workspace feature's route shows from a rail click (or a link) until its page renders
 * (#2063): the content area says the new feature is loading at once, instead of the previous
 * feature's page staying on screen with no sign. Each feature route's `loading.tsx` renders it.
 */
export function FeatureRouteLoading({ label }: { label?: string }) {
  return (
    <div data-feature-loading="" className="flex min-h-0 w-full flex-1 justify-center">
      <Loading label={label ? `Loading ${label}…` : 'Loading…'} />
    </div>
  );
}

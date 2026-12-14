'use client';

/** Platform settings › Access › Features: what the platform offers every organization ("Platform
 *  access", first and by default), what a new organization starts offering ("Default organization
 *  access"), or an organization's Features (its "<O> access"), picked atop. */
import { FeatureAccess } from '@/app/workspace/[workspaceId]/settings/features/feature-access';
import { NEW_ORGANIZATIONS_TARGET, PLATFORM_TARGET } from '@/lib/access-model/target';
import { platformFeaturePage } from '../../features/features-paths';
import { OrganizationOffer } from '../organization-offer';
import { PlatformFeatures } from '../platform-features';

export default function PlatformFeaturesPage() {
  return (
    <OrganizationOffer
      platform
      newOrganizations
      render={({ target, initialPolicy, onPolicyChange, pickerPrefix }) =>
        target === PLATFORM_TARGET || target === NEW_ORGANIZATIONS_TARGET ? (
          <PlatformFeatures target={target} pickerPrefix={pickerPrefix} />
        ) : (
          <FeatureAccess
            workspaceId={target}
            initialPolicy={initialPolicy}
            onPolicyChange={onPolicyChange}
            pickerPrefix={pickerPrefix}
            featureHref={(key) => platformFeaturePage(key, target)}
          />
        )
      }
    />
  );
}

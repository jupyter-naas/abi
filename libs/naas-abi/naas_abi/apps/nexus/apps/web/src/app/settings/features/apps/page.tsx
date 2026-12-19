'use client';

/** Platform settings › Features › Apps: the apps of the modules an organization
 *  lets its workspaces offer (its "<O> access"), or those a new organization starts with
 *  ("Default organization access"), picked atop as on Access › Modules (#1982). */
import { PLATFORM_PAGE_DESCRIPTIONS } from '@/components/settings/settings-page-descriptions';
import { ModuleItemsPage } from '@/components/settings/module-items-page';
import { platformModulesHref } from '@/components/settings/module-items-page-model';
import { OrganizationOffer } from '../../access/organization-offer';

export default function PlatformAppsPage() {
  return (
    <OrganizationOffer
      newOrganizations
      render={({ target, pickerPrefix }) => (
        <ModuleItemsPage
          page="apps"
          target={target}
          pickerPrefix={pickerPrefix}
          description={PLATFORM_PAGE_DESCRIPTIONS['features-apps']}
          modulesHref={(module) => platformModulesHref(target, module)}
        />
      )}
    />
  );
}

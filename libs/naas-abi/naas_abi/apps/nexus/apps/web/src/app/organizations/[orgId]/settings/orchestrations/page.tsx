'use client';

/**
 * Organization › Features › Orchestrations: the jobs, workflows and pipelines of the modules "<O> access" lets every
 * workspace of the organization offer, Access › Modules on those kinds (#1982). Its owners and
 * admins see what it allows and narrow it; the platform admin sees every item and widens it.
 */
import { useParams } from 'next/navigation';
import { ORGANIZATION_PAGE_DESCRIPTIONS } from '@/components/settings/settings-page-descriptions';
import { ModuleItemsPage } from '@/components/settings/module-items-page';
import { orgModulesHref } from '@/components/settings/module-items-page-model';
import { orgTarget } from '@/lib/access-model/target';
import '@/app/organizations/[orgId]/settings/users/users.css';

export default function OrgOrchestrationsPage() {
  const orgId = useParams().orgId as string;
  return (
    <ModuleItemsPage
      key={orgId}
      page="orchestrations"
      target={orgTarget(orgId)}
      description={ORGANIZATION_PAGE_DESCRIPTIONS.orchestrations}
      modulesHref={(module) => orgModulesHref(orgId, module)}
    />
  );
}

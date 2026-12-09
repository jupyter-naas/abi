import { describe, expect, it } from 'vitest';
import {
  isPlatformSettingsPath,
  PLATFORM_SETTINGS_SECTIONS,
  platformSettingsRedirect,
} from './redirects';
import { LEGACY_WORKSPACE_SETTINGS_SLUGS } from './tables';

describe('old table pages', () => {
  it('go to the same table under /settings/tables', () => {
    expect(platformSettingsRedirect('/settings/workspace_members')).toBe(
      '/settings/tables/workspace_members'
    );
    expect(platformSettingsRedirect('/settings/users/user-1')).toBe('/settings/tables/users/user-1');
    expect(platformSettingsRedirect('/settings/users/user-1', '?x=1')).toBe('/settings/tables/users/user-1?x=1');
    // An IAM id is a person's page under Users, not a row.
    expect(platformSettingsRedirect('/settings/users/usr_1')).toBeNull();
    expect(platformSettingsRedirect('/settings/workspace_resource_policies/ws-1~maps')).toBe(
      '/settings/tables/workspace_resource_policies/ws-1~maps'
    );
  });

  it('drop the suffix a table named like a workspace settings path had', () => {
    expect(platformSettingsRedirect('/settings/secrets_table')).toBe('/settings/tables/secrets');
    expect(platformSettingsRedirect('/settings/ontologies_table/o-1')).toBe(
      '/settings/tables/ontologies/o-1'
    );
  });

  it('leave the sections, the index and legacy workspace links alone', () => {
    for (const path of [
      '/settings',
      '/settings/tables',
      '/settings/tables/users',
      '/settings/system',
      '/settings/system/orchestrations',
      '/settings/system/bus',
      '/settings/activity/traces',
      '/settings/resources/models',
      '/settings/data/documents',
      '/settings/access',
      '/settings/access/policies',
      '/settings/access/policies/builtin.owner',
      '/settings/users/usr_1',
    ]) {
      expect(platformSettingsRedirect(path)).toBeNull();
    }
    expect(platformSettingsRedirect('/settings/infrastructure')).toBeNull();
    for (const slug of LEGACY_WORKSPACE_SETTINGS_SLUGS) {
      expect(platformSettingsRedirect(`/settings/${slug}`)).toBeNull();
    }
  });
});

describe('old System links', () => {
  it('open the tab as its page, its query kept', () => {
    expect(platformSettingsRedirect('/workspace/ws-1/admin/system')).toBe('/settings/system');
    expect(platformSettingsRedirect('/workspace/ws-1/admin/system', '?tab=nats')).toBe(
      '/settings/system/nats'
    );
    expect(
      platformSettingsRedirect('/workspace/ws-1/admin/system', '?tab=traces&trace=abc&span=d')
    ).toBe('/settings/activity/traces?trace=abc&span=d');
    expect(
      platformSettingsRedirect('/org/acme/workspace/ws-1/admin/system', '?tab=data&service=cache')
    ).toBe('/settings/data/cache');
  });

  it('send the Data page to the service page, and Live traffic, Traces and Events to Activity', () => {
    expect(platformSettingsRedirect('/settings/system/data')).toBe('/settings/data/knowledge-graph');
    expect(platformSettingsRedirect('/settings/system/data', '?service=email&item=m-1')).toBe(
      '/settings/resources/email?item=m-1'
    );
    expect(platformSettingsRedirect('/settings/system/traffic')).toBe('/settings/activity/traffic');
    expect(platformSettingsRedirect('/settings/system/traces/', '?trace=abc')).toBe(
      '/settings/activity/traces?trace=abc'
    );
    expect(platformSettingsRedirect('/settings/system/events')).toBe('/settings/activity/events');
    expect(platformSettingsRedirect('/settings/system/nats')).toBeNull();
  });

  it('send Jobs, renamed, to Orchestrations with its query', () => {
    expect(platformSettingsRedirect('/settings/system/jobs')).toBe('/settings/system/orchestrations');
    expect(platformSettingsRedirect('/settings/system/jobs/', '?job=ops.billing%2Fsync&view=runs')).toBe(
      '/settings/system/orchestrations?job=ops.billing%2Fsync&view=runs'
    );
    expect(platformSettingsRedirect('/workspace/ws-1/admin/system', '?tab=jobs&run=a%2Fb%3A1')).toBe(
      '/settings/system/orchestrations?run=a%2Fb%3A1'
    );
    // Only a renamed view: an inherited name is no view.
    expect(platformSettingsRedirect('/settings/system/constructor')).toBeNull();
  });

  it('send Access to Platform › Access', () => {
    expect(platformSettingsRedirect('/workspace/ws-1/admin/system', '?tab=access')).toBe(
      '/settings/access'
    );
    expect(platformSettingsRedirect('/settings/system/access')).toBe('/settings/access');
  });

  it('send Modules & features, removed with the sets, to Platform › Access', () => {
    expect(platformSettingsRedirect('/settings/modules')).toBe('/settings/access');
    expect(platformSettingsRedirect('/settings/modules', '?org=acme')).toBe('/settings/access?org=acme');
  });

  it('send Roles & permissions to the page of Access it opened, People & roles to Users', () => {
    expect(platformSettingsRedirect('/settings/roles')).toBe('/settings/access');
    expect(platformSettingsRedirect('/settings/roles', '?section=policies')).toBe('/settings/access/policies');
    expect(platformSettingsRedirect('/settings/roles', '?section=policies&policy=builtin.owner')).toBe(
      '/settings/access/policies/builtin.owner'
    );
    expect(platformSettingsRedirect('/settings/roles', '?section=people')).toBe('/settings/users');
    expect(platformSettingsRedirect('/settings/roles', '?section=people&person=usr_1')).toBe('/settings/users/usr_1');
    expect(platformSettingsRedirect('/settings/roles', '?section=audit')).toBe('/settings/access/audit');
    expect(platformSettingsRedirect('/organizations/org-1/settings/roles', '?section=groups')).toBe(
      '/organizations/org-1/settings/groups'
    );
    expect(platformSettingsRedirect('/workspace/ws-1/settings/permissions', '?section=people')).toBe(
      '/workspace/ws-1/settings/users'
    );
  });

  it('send the Console, removed, to Settings', () => {
    expect(platformSettingsRedirect('/settings/console')).toBe('/settings');
    expect(platformSettingsRedirect('/settings/console/')).toBe('/settings');
    expect(isPlatformSettingsPath('/settings/console')).toBe(false);
  });

  it('send Events to Activity › Events', () => {
    expect(platformSettingsRedirect('/workspace/ws-1/admin/events')).toBe('/settings/activity/events');
    expect(platformSettingsRedirect('/org/acme/workspace/ws-1/admin/events')).toBe(
      '/settings/activity/events'
    );
  });

  it('leave the rest of a workspace alone', () => {
    expect(platformSettingsRedirect('/workspace/ws-1/admin/services')).toBeNull();
    expect(platformSettingsRedirect('/workspace/ws-1/chat')).toBeNull();
  });
});

describe('PLATFORM_SETTINGS_SECTIONS', () => {
  it('is the first segment of each section path', () => {
    expect(PLATFORM_SETTINGS_SECTIONS).toEqual([
      'general',
      'theme',
      'tables',
      'system',
      'activity',
      'resources',
      'data',
      'organizations',
      'users',
      'access',
      'drives',
    ]);
  });

  it('serves Create user at /settings/users/new and a person at /settings/users/<IAM id>, never redirected to a users row', () => {
    expect(platformSettingsRedirect('/settings/users/new')).toBeNull();
    expect(isPlatformSettingsPath('/settings/users/new')).toBe(true);
    expect(platformSettingsRedirect('/settings/users/usr_a')).toBeNull();
    expect(isPlatformSettingsPath('/settings/users/usr_a')).toBe(true);
    expect(platformSettingsRedirect('/settings/users/user-48f0f9a98e27')).toBe('/settings/tables/users/user-48f0f9a98e27');
  });

  it('serves Users, never redirected to the users table (its rows still are)', () => {
    expect(platformSettingsRedirect('/settings/users')).toBeNull();
    expect(platformSettingsRedirect('/settings/users/')).toBeNull();
    expect(isPlatformSettingsPath('/settings/users')).toBe(true);
  });

  it('serves Drives, never sent to a workspace as a legacy link', () => {
    expect(platformSettingsRedirect('/settings/drives')).toBeNull();
    expect(isPlatformSettingsPath('/settings/drives')).toBe(true);
  });

  it('serves Organizations, never redirected to the organizations table', () => {
    expect(platformSettingsRedirect('/settings/organizations')).toBeNull();
    expect(platformSettingsRedirect('/settings/organization_members')).toBe(
      '/settings/tables/organization_members'
    );
  });
});

describe('isPlatformSettingsPath', () => {
  it('is the index and the sections', () => {
    expect(isPlatformSettingsPath('/settings')).toBe(true);
    expect(isPlatformSettingsPath('/settings/tables/users')).toBe(true);
    expect(isPlatformSettingsPath('/settings/system/events')).toBe(true);
    expect(isPlatformSettingsPath('/settings/activity/events')).toBe(true);
    expect(isPlatformSettingsPath('/settings/resources/models')).toBe(true);
    expect(isPlatformSettingsPath('/settings/data')).toBe(true);
    expect(isPlatformSettingsPath('/settings/access/groups')).toBe(true);
    expect(isPlatformSettingsPath('/settings/roles')).toBe(false);
    expect(isPlatformSettingsPath('/settings/organizations')).toBe(true);
    expect(isPlatformSettingsPath('/settings/modules')).toBe(false);
    expect(isPlatformSettingsPath('/settings/members')).toBe(false);
    expect(isPlatformSettingsPath('/settings/tablesx')).toBe(false);
  });

  it("serves a feature's detail pages under /settings/features/, bare /settings/features staying a workspace link", () => {
    expect(isPlatformSettingsPath('/settings/features/datasets')).toBe(true);
    expect(isPlatformSettingsPath('/settings/features/vectors')).toBe(true);
    for (const page of ['models', 'search', 'files', 'ontologies']) {
      expect(isPlatformSettingsPath(`/settings/features/${page}`)).toBe(true);
    }
    expect(isPlatformSettingsPath('/settings/features')).toBe(false);
    expect(isPlatformSettingsPath('/settings/features/unknown')).toBe(false);
  });
});

describe('Datasets and Vectors, moved from Access to Features (#1911)', () => {
  it('send their old Access links to Features, the organization picked kept', () => {
    expect(platformSettingsRedirect('/settings/access/datasets', '?org=org-1')).toBe('/settings/features/datasets?org=org-1');
    expect(platformSettingsRedirect('/settings/access/vectors')).toBe('/settings/features/vectors');
    expect(platformSettingsRedirect('/settings/access/features')).toBeNull();
  });
});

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
      '/settings/system/traces',
      '/settings/activity',
      '/settings/activity/requests',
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
    ).toBe('/settings/system/traces?trace=abc&span=d');
    expect(
      platformSettingsRedirect('/org/acme/workspace/ws-1/admin/system', '?tab=data&service=cache')
    ).toBe('/settings/data/cache');
  });

  it("send the Data page to the service page, Live traffic to Traces' Live mode and Events to Activity", () => {
    expect(platformSettingsRedirect('/settings/system/data')).toBe('/settings/data/knowledge-graph');
    expect(platformSettingsRedirect('/settings/system/data', '?service=email&item=m-1')).toBe(
      '/settings/resources/email?item=m-1'
    );
    expect(platformSettingsRedirect('/settings/system/traffic')).toBe('/settings/system/traces?view=live');
    // Traces is a System page again: nothing to redirect.
    expect(platformSettingsRedirect('/settings/system/traces/', '?trace=abc')).toBeNull();
    expect(platformSettingsRedirect('/settings/system/events')).toBe('/settings/activity');
    expect(platformSettingsRedirect('/settings/system/events', '?view=types')).toBe('/settings/activity?view=types');
    expect(platformSettingsRedirect('/settings/system/nats')).toBeNull();
  });

  it('send Live traffic and Traces of the Activity group to Traces under System, their query kept', () => {
    expect(platformSettingsRedirect('/settings/activity/traces')).toBe('/settings/system/traces');
    expect(platformSettingsRedirect('/settings/activity/traces', '?trace=abc&span=d')).toBe(
      '/settings/system/traces?trace=abc&span=d'
    );
    expect(platformSettingsRedirect('/settings/activity/traces/', '?service=ops&errors=true')).toBe(
      '/settings/system/traces?service=ops&errors=true'
    );
    expect(platformSettingsRedirect('/settings/activity/traffic')).toBe('/settings/system/traces?view=live');
    expect(platformSettingsRedirect('/workspace/ws-1/admin/system', '?tab=traffic')).toBe(
      '/settings/system/traces?view=live'
    );
    // The Activity page and Requests stay where they are.
    expect(platformSettingsRedirect('/settings/activity')).toBeNull();
    expect(platformSettingsRedirect('/settings/activity/requests')).toBeNull();
  });

  it('opens Requests for a link to the Activity log, its actor and event kept (#1873)', () => {
    expect(platformSettingsRedirect('/settings/activity/log')).toBe('/settings/activity/requests');
    expect(platformSettingsRedirect('/settings/activity/log/', '?in=usr_a')).toBe(
      '/settings/activity/requests?actor=usr_a&view=requests'
    );
    // The data browser's event id: the actor percent-encoded, then its seq.
    expect(platformSettingsRedirect('/settings/activity/log', '?in=svc%2Fworker&item=svc%252Fworker%2F12')).toBe(
      '/settings/activity/requests?actor=svc%2Fworker&request=svc%2Fworker%2F12&view=requests'
    );
    expect(platformSettingsRedirect('/settings/system/requests')).toBe('/settings/activity/requests');
  });

  it('send Events and the Event store to the one Activity page, their query kept (#1871)', () => {
    expect(platformSettingsRedirect('/settings/activity/events')).toBe('/settings/activity');
    expect(platformSettingsRedirect('/settings/activity/events/', '?view=events&type=t&event=e1')).toBe(
      '/settings/activity?view=events&type=t&event=e1'
    );
    expect(platformSettingsRedirect('/settings/activity/event-store')).toBe('/settings/activity?view=types');
    expect(platformSettingsRedirect('/settings/activity/event-store', '?q=bus')).toBe(
      '/settings/activity?q=bus&view=types'
    );
    // A stored event the Event store opened opens in Events.
    expect(platformSettingsRedirect('/settings/activity/event-store', '?in=types&item=e1')).toBe(
      '/settings/activity?view=events&event=e1'
    );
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
    expect(platformSettingsRedirect('/settings/roles', '?section=audit')).toBe('/settings/activity?view=events&scope=admin');
    expect(platformSettingsRedirect('/organizations/org-1/settings/roles', '?section=groups')).toBe(
      '/organizations/org-1/settings/groups'
    );
    expect(platformSettingsRedirect('/workspace/ws-1/settings/permissions', '?section=people')).toBe(
      '/workspace/ws-1/settings/users'
    );
  });

  it("send Access › Audit, removed, to Activity's Administration filter, its filters and change kept (#1862)", () => {
    expect(platformSettingsRedirect('/settings/access/audit')).toBe('/settings/activity?view=events&scope=admin');
    expect(platformSettingsRedirect('/settings/access/audit/', '?actor=usr_1&event=e1')).toBe(
      '/settings/activity?view=events&scope=admin&actor=usr_1&event=e1'
    );
  });

  it('send the Console, removed, to Settings', () => {
    expect(platformSettingsRedirect('/settings/console')).toBe('/settings');
    expect(platformSettingsRedirect('/settings/console/')).toBe('/settings');
    expect(isPlatformSettingsPath('/settings/console')).toBe(false);
  });

  it('send Events to Activity', () => {
    expect(platformSettingsRedirect('/workspace/ws-1/admin/events')).toBe('/settings/activity');
    expect(platformSettingsRedirect('/org/acme/workspace/ws-1/admin/events')).toBe(
      '/settings/activity'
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
      'language',
      'announcements',
      'tables',
      'system',
      'activity',
      'resources',
      'data',
      'organizations',
      'users',
      'analytics',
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

  it('serves Analytics, never sent to a workspace as a legacy link (#2192)', () => {
    expect(platformSettingsRedirect('/settings/analytics')).toBeNull();
    expect(isPlatformSettingsPath('/settings/analytics')).toBe(true);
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
    expect(isPlatformSettingsPath('/settings/activity')).toBe(true);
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
    for (const page of ['models', 'search', 'files', 'ontologies', 'agents', 'apps', 'orchestrations']) {
      expect(isPlatformSettingsPath(`/settings/features/${page}`)).toBe(true);
    }
    expect(isPlatformSettingsPath('/settings/features')).toBe(false);
    // Bare `/settings/agents`, `/settings/apps`, `/settings/orchestrations` stay workspace links (#1982).
    for (const page of ['agents', 'apps', 'orchestrations']) {
      expect(isPlatformSettingsPath(`/settings/${page}`)).toBe(false);
      expect(platformSettingsRedirect(`/settings/${page}`)).toBeNull();
    }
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

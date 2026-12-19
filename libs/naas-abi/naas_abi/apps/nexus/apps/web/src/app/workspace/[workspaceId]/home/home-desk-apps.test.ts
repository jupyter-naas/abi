import { describe, expect, it } from 'vitest';

import { appsForHomeDesk } from './home-desk-apps';
import type { AppItem } from '@/stores/apps';

function app(partial: Partial<AppItem> & Pick<AppItem, 'app_id'>): AppItem {
  return {
    module_path: 'external.allianz',
    app_name: partial.app_id.split(':').pop() ?? 'x',
    category: 'marketplace',
    name: partial.app_id,
    description: '',
    installed: true,
    url: '/app-html/remote/external.allianz/x/',
    ...partial,
  };
}

describe('appsForHomeDesk', () => {
  it('keeps the Allianz APS hub on the desk, not the sub-category apps', () => {
    const apps = [
      app({ app_id: 'remote/external.allianz:aps', name: 'Allianz APS' }),
      app({ app_id: 'remote/external.allianz:accounting', name: 'Accounting' }),
      app({ app_id: 'bob:allianz-portal', name: 'Portal', module_path: 'bob', url: 'https://example.test' }),
    ];
    expect(appsForHomeDesk(apps).map((a) => a.app_id)).toEqual([
      'remote/external.allianz:aps',
      'bob:allianz-portal',
    ]);
  });

  it('keeps other remote modules on the desk', () => {
    const apps = [
      app({
        app_id: 'remote/operations.audit_it:access',
        module_path: 'operations.audit_it',
        name: 'Access',
      }),
    ];
    expect(appsForHomeDesk(apps)).toHaveLength(1);
  });
});
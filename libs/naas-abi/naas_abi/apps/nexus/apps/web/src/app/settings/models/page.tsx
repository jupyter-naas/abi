'use client';

import { useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { OrgSettingsPageHeader } from '@/app/organizations/[orgId]/settings/components/org-settings-page-header';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import { ModelSets } from './model-sets';

/** Platform settings › Models: the model sets (who chats with which model directly). */
export default function PlatformModelsPage() {
  const t = useTranslations('settings.platform.models');
  const tc = useTranslations('common');
  const [nonce, setNonce] = useState(0);
  return (
    <div className="access-settings-page">
      <OrgSettingsPageHeader
        title={tc('models')}
        subtitle={t('subtitle')}
        actions={
          <button
            type="button"
            className="org-settings-users-secondary-button"
            data-action="refresh"
            onClick={() => setNonce((n) => n + 1)}
            title={tc('refresh')}
            aria-label={tc('refresh')}
          >
            <RefreshCw size={16} />
          </button>
        }
      />
      <ModelSets nonce={nonce} />
    </div>
  );
}

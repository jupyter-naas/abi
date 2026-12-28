'use client';

import { useTranslations } from 'next-intl';
import { useNavText } from '@/components/shell/nav-registry';
import { MapsDatasetGroups } from './maps-section';
import './maps-components.css';

/**
 * Desktop / shared library chrome. Mobile list uses MapsSection via the shell.
 */
export function MapsLibrary() {
  const t = useTranslations('maps.library');
  const nav = useNavText();
  return (
    <div className="maps-library">
      <div className="maps-library-intro">
        <h2>{nav.label('maps')}</h2>
        <p>{t('intro')}</p>
      </div>

      <div className="maps-library-sources">
        <MapsDatasetGroups dense />
      </div>
    </div>
  );
}

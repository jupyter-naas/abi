'use client';

import { useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { useNavText } from '@/components/shell/nav-registry';
import { Menu, MenuBar, type MenuEntry } from '@/components/ui/menu';
import { mapsDeploymentRestrictsLayerCatalog } from '@/app/workspace/[workspaceId]/maps/lib/maps-deployment';
import { mapsSettingsPath } from '@/app/workspace/[workspaceId]/maps/lib/maps-route';

/**
 * The Maps section's app menu bar, sitting in the topnav through
 * `Header nav=`. File → New layer / GeoJSON layers modals; Settings → Maps.
 */
export function MapsMenuBar({
  workspaceId,
  onNewLayer,
  onNewBasemap,
  onGeoJsonLayers,
}: {
  workspaceId: string | null;
  onNewLayer: () => void;
  onNewBasemap: () => void;
  onGeoJsonLayers: () => void;
}) {
  const router = useRouter();
  const t = useTranslations('maps.menu');
  const tc = useTranslations('common');
  const nav = useNavText();
  const needsWorkspace = { disabled: !workspaceId, title: workspaceId ? undefined : t('needsWorkspace') };
  const items: MenuEntry[] = [
    ...(mapsDeploymentRestrictsLayerCatalog()
      ? []
      : ([
          { id: 'new-layer', label: t('newLayer'), ...needsWorkspace, keepOpen: true, onSelect: onNewLayer },
          { id: 'new-basemap', label: t('newBasemap'), ...needsWorkspace, keepOpen: true, onSelect: onNewBasemap },
          { id: 'geojson-layers', label: t('geojsonLayers'), keepOpen: true, onSelect: onGeoJsonLayers },
          { id: 'sep-settings', kind: 'separator' },
        ] satisfies MenuEntry[])),
    { id: 'settings', label: tc('settings'), ...needsWorkspace, onSelect: () => workspaceId && router.push(mapsSettingsPath(workspaceId)) },
  ];

  return (
    <MenuBar label={t('menus')} title={nav.label('maps')} testId="maps-menu-bar">
      <Menu label={t('file')} testId="maps-menu-file" itemTestIdPrefix="maps-menuitem-" items={items} />
    </MenuBar>
  );
}

'use client';

import { useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { useNavText } from '@/components/shell/nav-registry';
import { Menu, MenuBar } from '@/components/ui/menu';

/**
 * The Search section's app menu bar, sitting in the topnav through
 * `Header nav=`. Same shape as the Ontology bar: a section label, then File.
 * Topics are created in Settings → Search, so "New topic" goes there.
 */
export function SearchMenuBar({ workspaceId, canEdit }: { workspaceId: string; canEdit: boolean }) {
  const t = useTranslations('search.menu');
  const tc = useTranslations('common');
  const nav = useNavText();
  const router = useRouter();
  return (
    <MenuBar label={t('label')} title={nav.label('search')} testId="search-menu-bar">
      <Menu
        label={tc('file')}
        items={[{
          id: 'new-topic',
          label: t('newTopic'),
          disabled: !canEdit,
          title: canEdit ? undefined : t('editorsOnly'),
          onSelect: () => router.push(`/workspace/${encodeURIComponent(workspaceId)}/settings/search`),
        }]}
      />
    </MenuBar>
  );
}

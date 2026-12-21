'use client';

import { useTranslations } from 'next-intl';
import { getFeatureForWorkspacePath, getWorkspaceHomePath } from '@/lib/feature-access';
import { navFeature, useNavText } from '@/components/shell/nav-registry';
import type { SidebarSection } from '@/stores/workspace';
import Link from 'next/link';
import { useParams, useSearchParams } from 'next/navigation';
import { useTenant } from '@/contexts/tenant-context';
import { workspaceOrPlatformColors } from '@/lib/platform-colors';
import { useWorkspaceStore } from '@/stores/workspace';

function isLightColor(hex: string): boolean {
  const c = hex.replace('#', '');
  const r = parseInt(c.substring(0, 2), 16);
  const g = parseInt(c.substring(2, 4), 16);
  const b = parseInt(c.substring(4, 6), 16);
  return (0.299 * r + 0.587 * g + 0.114 * b) / 255 > 0.6;
}

export default function WorkspaceFeatureNotAvailablePage() {
  const t = useTranslations('help.notAvailable');
  const nav = useNavText();
  const params = useParams();
  const searchParams = useSearchParams();
  const tenant = useTenant();
  const workspaceId = String(params.workspaceId ?? '');
  const from = searchParams.get('from');
  // Home: every workspace has it, whatever features it offers.
  const fallbackPath = getWorkspaceHomePath(workspaceId);
  // The blocked feature's name, as the rail says it; a feature with no rail entry stays "this section".
  const feature = from ? navFeature(getFeatureForWorkspacePath(from) as SidebarSection | null) : undefined;
  const section = feature ? nav.label(feature.id) : null;

  // Inside the workspace: its colors win over the platform's (Platform Settings › General).
  const workspaceTheme = useWorkspaceStore(
    (state) => state.workspaces.find((w) => w.id === state.currentWorkspaceId)?.theme
  );
  const { primary: primaryColor, accent: accentColor } = workspaceOrPlatformColors(workspaceTheme, tenant);
  const cardColor = tenant.login_card_color || '#FFFFFF';
  const radius = `${tenant.login_border_radius || '0'}px`;
  const cardIsLight = isLightColor(cardColor);
  const textColor = tenant.login_text_color || (cardIsLight ? '#1a1a1a' : '#ffffff');
  const mutedTextColor = cardIsLight ? 'rgba(0,0,0,0.55)' : 'rgba(255,255,255,0.55)';

  return (
    <div className="flex h-full w-full items-center justify-center bg-background p-6">
      <div
        className="w-full"
        style={{
          maxWidth: tenant.login_card_max_width || '440px',
          padding: tenant.login_card_padding || '2.5rem 3rem 3rem',
          backgroundColor: cardColor,
          borderRadius: radius,
          color: textColor,
        }}
      >
        <h1 className="text-2xl font-bold leading-tight">{t('title')}</h1>
        <p className="mt-3 text-sm" style={{ color: mutedTextColor }}>
          {section ? t('reason', { section }) : t('reasonUnknown')}
        </p>
        <Link
          href={fallbackPath}
          className="mt-6 flex h-11 w-full items-center justify-center px-4 text-sm font-medium text-white transition-all"
          style={{ backgroundColor: primaryColor, borderRadius: radius }}
          onMouseEnter={(e) => {
            e.currentTarget.style.backgroundColor = accentColor;
          }}
          onMouseLeave={(e) => {
            e.currentTarget.style.backgroundColor = primaryColor;
          }}
        >
          {t('back')}
        </Link>
      </div>
    </div>
  );
}

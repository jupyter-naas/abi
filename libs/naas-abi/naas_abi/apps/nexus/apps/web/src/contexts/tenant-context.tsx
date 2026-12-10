'use client';

import { usePathname } from 'next/navigation';
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type Dispatch,
  type SetStateAction,
} from 'react';
import { getApiUrl } from '@/lib/config';
import { safeBranding } from '@/lib/branding-values';
import { applyTenantShellBranding } from '@/lib/tenant-shell';

interface TenantConfig {
  apps: {
    name: string;
    url: string;
    description?: string | null;
    icon_emoji?: string | null;
  }[];
  /** The site's name (Platform Settings › General); the tab title stands in without one. */
  name?: string | null;
  tab_title: string;
  favicon_url: string | null;
  logo_url?: string | null;
  og_title?: string | null;
  og_description?: string | null;
  og_image_url?: string | null;
  logo_rectangle_url?: string | null;
  logo_emoji?: string | null;
  /** The platform's colors: a platform admin's (Platform Settings › General), else `tenant:`'s. */
  primary_color: string;
  accent_color: string;
  configured_primary_color?: string | null;
  configured_accent_color?: string | null;
  colors_customized?: boolean;
  background_color: string;
  font_family?: string | null;
  font_url?: string | null;
  login_card_max_width: string;
  login_card_padding: string;
  login_card_color: string;
  login_text_color?: string | null;
  login_input_color: string;
  login_border_radius: string;
  login_bg_image_url?: string | null;
  show_terms_footer: boolean;
  show_powered_by: boolean;
  login_footer_text?: string | null;
}

const DEFAULT_TENANT: TenantConfig = {
  apps: [],
  name: null,
  tab_title: 'ABI Nexus | naas.ai',
  favicon_url: null,
  logo_url: null,
  og_title: null,
  og_description: null,
  og_image_url: null,
  logo_rectangle_url: null,
  logo_emoji: null,
  primary_color: '#34D399',
  accent_color: '#1FA574',
  background_color: '#FFFFFF',
  font_family: null,
  font_url: null,
  login_card_max_width: '440px',
  login_card_padding: '2.5rem 3rem 3rem',
  login_card_color: '#FFFFFF',
  login_text_color: null,
  login_input_color: '#F4F4F4',
  login_border_radius: '0',
  login_bg_image_url: null,
  show_terms_footer: false,
  show_powered_by: true,
  login_footer_text: null,
};

const TenantContext = createContext<TenantConfig>(DEFAULT_TENANT);

export function useTenant() {
  return useContext(TenantContext);
}

export interface TenantStatus {
  /** Whether `GET /api/tenant` answered: before, `useTenant` gives the built-in defaults. */
  loaded: boolean;
  /** Read the tenant again (after Platform Settings › General saved the colors). */
  reload: () => Promise<void>;
}

const TenantStatusContext = createContext<TenantStatus>({ loaded: false, reload: async () => undefined });

export function useTenantStatus(): TenantStatus {
  return useContext(TenantStatusContext);
}

/** The page's own name ahead of the section, e.g. the open app in Apps. */
type TitleDetail = { detail: string; pathname: string } | null;
const TitleDetailContext = createContext<Dispatch<SetStateAction<TitleDetail>>>(() => {});

/**
 * Prefix the tab title with what the page has open:
 * "People Intelligence | Apps | <tab title>". Cleared on unmount, and only
 * honoured on the route that set it so it never leaks onto the next page.
 */
export function useDocumentTitleDetail(detail?: string | null): void {
  const setDetail = useContext(TitleDetailContext);
  const pathname = usePathname();

  useEffect(() => {
    const value = detail?.trim();
    if (!value || !pathname) return;
    const entry = { detail: value, pathname };
    setDetail(entry);
    return () => setDetail((current) => (current === entry ? null : current));
  }, [setDetail, detail, pathname]);
}

/** Map workspace path segment to nav label for document title */
const WORKSPACE_SEGMENT_TITLE: Record<string, string> = {
  chat: 'Chat',
  search: 'Search',
  ontology: 'Ontology',
  graph: 'Knowledge Graph',
  files: 'Files',
  lab: 'Code',
  code: 'Code',
  slides: 'Slides',
  apps: 'Apps',
  marketplace: 'Marketplace',
  help: 'Help',
  settings: 'Settings',
  organization: 'Settings',
  account: 'Settings',
};

function getPageTitle(pathname: string, tabTitle: string, detail?: string): string {
  const base = getSectionTitle(pathname, tabTitle);
  return detail ? `${detail} | ${base}` : base;
}

function getSectionTitle(pathname: string, tabTitle: string): string {
  // Auth routes and login: use config title only
  if (pathname.startsWith('/auth/') || pathname.startsWith('/org/')) {
    return tabTitle;
  }
  // Account is global (not workspace-scoped) but part of unified Settings.
  if (pathname.startsWith('/account')) {
    return `Settings | ${tabTitle}`;
  }
  // Workspace routes: "Nav item | Config title"
  const workspaceMatch = pathname.match(/^\/workspace\/[^/]+\/([^/]+)/);
  if (workspaceMatch) {
    const segment = workspaceMatch[1].toLowerCase();
    const pageName = WORKSPACE_SEGMENT_TITLE[segment] || segment.charAt(0).toUpperCase() + segment.slice(1);
    return `${pageName} | ${tabTitle}`;
  }
  return tabTitle;
}

function applyFavicon(url: string) {
  const selectors = [
    'link[rel="icon"]',
    'link[rel="shortcut icon"]',
    'link[rel="apple-touch-icon"]',
  ];

  for (const sel of selectors) {
    const existing = document.querySelector(sel) as HTMLLinkElement | null;
    if (existing) {
      existing.href = url;
    } else {
      const link = document.createElement('link');
      link.rel = sel.includes('apple') ? 'apple-touch-icon' : 'icon';
      link.href = url;
      document.head.appendChild(link);
    }
  }
}

export function TenantProvider({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [tenant, setTenant] = useState<TenantConfig>(DEFAULT_TENANT);
  const tenantFaviconUrlRef = useRef<string | null>(null);
  const pathnameRef = useRef(pathname);
  const tenantTabTitleRef = useRef(tenant.tab_title);
  const [titleDetail, setTitleDetail] = useState<TitleDetail>(null);
  const detail = titleDetail && titleDetail.pathname === pathname ? titleDetail.detail : undefined;
  const detailRef = useRef(detail);
  pathnameRef.current = pathname;
  tenantTabTitleRef.current = tenant.tab_title;
  detailRef.current = detail;

  const [loaded, setLoaded] = useState(false);
  const reload = useCallback(async () => {
    try {
      // Never a cached answer: a save in Platform Settings › General asks again.
      const res = await fetch(`${getApiUrl()}/api/tenant`, { cache: 'no-store' });
      const data = (res.ok ? await res.json() : null) as Partial<TenantConfig> | null;
      if (!data) return;
      setTenant({
        ...DEFAULT_TENANT,
        // A colour, font or image that fails its check keeps the default (#904, G8).
        ...safeBranding(data),
        apps: Array.isArray(data.apps) ? data.apps : [],
      });
      setLoaded(true);
    } catch {
      // Tenant endpoint unavailable — keep defaults
    }
  }, []);
  const status = useMemo(() => ({ loaded, reload }), [loaded, reload]);

  useEffect(() => {
    void reload();
  }, [reload]);

  useEffect(() => {
    applyTenantShellBranding(document.documentElement, tenant.login_border_radius);
  }, [tenant.login_border_radius]);

  const applyTitleAndFavicon = () => {
    const title = getPageTitle(pathname, tenant.tab_title, detail);
    document.title = title;
    if (tenant.favicon_url) {
      tenantFaviconUrlRef.current = tenant.favicon_url;
      applyFavicon(tenant.favicon_url);
    }
  };

  // Re-apply tenant title and favicon on every navigation so they persist
  // over route-level metadata (e.g. auth layout "Sign In").
  // Use multiple delays so we win after Next.js metadata on heavy routes (e.g. chat).
  useEffect(() => {
    applyTitleAndFavicon();
    const t1 = setTimeout(applyTitleAndFavicon, 100);
    const t2 = setTimeout(applyTitleAndFavicon, 300);
    const t3 = setTimeout(applyTitleAndFavicon, 600);
    return () => {
      clearTimeout(t1);
      clearTimeout(t2);
      clearTimeout(t3);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tenant.tab_title, tenant.favicon_url, pathname, detail]);

  // Keep favicon and title persistent: re-apply when Next.js (or anything else)
  // mutates <head> after our initial apply (route metadata races).
  useEffect(() => {
    if (typeof document === 'undefined') return;

    const reapplyIfDrifted = () => {
      const expectedTitle = getPageTitle(pathnameRef.current, tenantTabTitleRef.current, detailRef.current);
      if (document.title !== expectedTitle) {
        document.title = expectedTitle;
      }
      if (tenantFaviconUrlRef.current) {
        const icon = document.querySelector('link[rel="icon"]') as HTMLLinkElement | null;
        if (icon && icon.href !== tenantFaviconUrlRef.current) {
          applyFavicon(tenantFaviconUrlRef.current);
        }
      }
    };

    if (tenant.favicon_url) {
      tenantFaviconUrlRef.current = tenant.favicon_url;
    }

    const observer = new MutationObserver(reapplyIfDrifted);
    observer.observe(document.head, {
      childList: true,
      subtree: true,
      characterData: true,
      attributes: true,
      attributeFilter: ['href'],
    });
    return () => observer.disconnect();
  }, [tenant.favicon_url, tenant.tab_title]);

  return (
    <TenantContext.Provider value={tenant}>
      <TenantStatusContext.Provider value={status}>
        <TitleDetailContext.Provider value={setTitleDetail}>{children}</TitleDetailContext.Provider>
      </TenantStatusContext.Provider>
    </TenantContext.Provider>
  );
}

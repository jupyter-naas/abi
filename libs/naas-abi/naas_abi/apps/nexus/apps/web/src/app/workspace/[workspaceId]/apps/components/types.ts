/**
 * Notion-style database model for the Apps section.
 *
 * Apps discovered from installed modules and tenant-level external apps are
 * normalised into a single `AppRecord` row, so every view (gallery, table,
 * list, board) reads one shape and every property is filterable, sortable and
 * groupable regardless of where the app came from. Splitting by module is a
 * grouping choice made inside the page — never a fixed layout.
 *
 * Filtering, search, sorting and grouping come from the shared database model
 * (`components/database-view`); this file only describes the app properties.
 */

import type { OpenAppModule } from '@/stores/workspace';
import {
  createSchema,
  type DatabaseSchema,
  type Filter as DatabaseFilter,
  type PropertyDef as DatabasePropertyDef,
  type RecordGroup as DatabaseRecordGroup,
  type SortRule as DatabaseSortRule,
  type ViewConfig as DatabaseViewConfig,
} from '@/components/database-view/model';

export {
  operatorNeedsValue,
  operatorsFor,
  type FilterOperator,
  type PropertyType,
} from '@/components/database-view/model';

// ---------------------------------------------------------------------------
// Raw API shapes
// ---------------------------------------------------------------------------

/** How an app opens: framed in Nexus, or in its own browser tab (a site that refuses the frame). */
export type AppOpenIn = 'embed' | 'new_tab';

export interface AppInfo {
  module_path: string;
  module_name?: string;
  app_name: string;
  app_id: string;
  category: string;
  name: string;
  description: string;
  url?: string | null;
  open_in?: AppOpenIn;
  avatar_url?: string | null;
  icon_emoji?: string | null;
  demo_login?: string | null;
  demo_password?: string | null;
  version?: string | null;
  author?: string | null;
  license?: string | null;
  keywords?: string[];
  tier?: string | null;
  maintainer?: string | null;
  agent?: string | null;
  installed: boolean;
  portal_sign_in?: boolean;
  enabled: boolean;
}

export interface AppsResponse {
  apps: AppInfo[];
}

export interface TenantApp {
  name: string;
  url: string;
  description?: string | null;
  icon_emoji?: string | null;
}

// ---------------------------------------------------------------------------
// Normalised row
// ---------------------------------------------------------------------------

export type AppSource = 'module' | 'external';

export interface AppRecord {
  /** Stable row id — the app_id for module apps, the URL for external ones. */
  id: string;
  source: AppSource;
  name: string;
  description: string;
  url: string;
  openIn: AppOpenIn;
  /** Its portal signs people in from Nexus (a secret in `pages_sso_secrets`). */
  portalSignIn: boolean;
  category: string;
  module: string;
  modulePath: string;
  tier: string;
  maintainer: string;
  author: string;
  version: string;
  license: string;
  keywords: string[];
  avatarUrl: string | null;
  iconEmoji: string | null;
  demoLogin: string | null;
  demoPassword: string | null;
  /** Original payload, kept for the metadata panel. Null for external apps. */
  app: AppInfo | null;
}

/** Last meaningful segment of a dotted module path, used when the API omits module_name. */
function moduleNameFromPath(modulePath: string): string {
  const parts = modulePath.split('.').filter(Boolean);
  return parts[parts.length - 1] ?? '';
}

export function toRecord(app: AppInfo): AppRecord {
  return {
    id: app.app_id,
    source: 'module',
    name: app.name,
    description: app.description ?? '',
    url: app.url ?? '',
    openIn: app.open_in === 'new_tab' ? 'new_tab' : 'embed',
    portalSignIn: app.portal_sign_in === true,
    category: app.category ?? '',
    module: app.module_name || moduleNameFromPath(app.module_path),
    modulePath: app.module_path,
    tier: app.tier ?? '',
    maintainer: app.maintainer ?? '',
    author: app.author ?? '',
    version: app.version ?? '',
    license: app.license ?? '',
    keywords: app.keywords ?? [],
    avatarUrl: app.avatar_url ?? null,
    iconEmoji: app.icon_emoji ?? null,
    demoLogin: app.demo_login ?? null,
    demoPassword: app.demo_password ?? null,
    app,
  };
}

export function toTenantRecord(app: TenantApp): AppRecord {
  return {
    id: app.url,
    source: 'external',
    name: app.name,
    description: app.description ?? '',
    url: app.url,
    openIn: 'embed',
    portalSignIn: false,
    category: 'external',
    module: '',
    modulePath: '',
    tier: '',
    maintainer: '',
    author: '',
    version: '',
    license: '',
    keywords: [],
    avatarUrl: null,
    iconEmoji: app.icon_emoji ?? null,
    demoLogin: null,
    demoPassword: null,
    app: null,
  };
}

/** Translate a row → the shared module shape consumed by the sidebar panel. */
export function recordToOpenModule(record: AppRecord): OpenAppModule {
  return {
    module_path: record.modulePath,
    module_name: record.module,
    name: record.name,
    description: record.description,
    logo_url: record.avatarUrl,
    icon_emoji: record.iconEmoji,
    category: record.category,
    app_url: record.url,
    demo_login: record.demoLogin,
    demo_password: record.demoPassword,
    maintainer: record.maintainer,
    tier: record.tier,
    version: record.version,
    author: record.author,
    license: record.license,
    keywords: record.keywords,
  };
}

// ---------------------------------------------------------------------------
// Properties
// ---------------------------------------------------------------------------

export type PropertyKey =
  | 'name'
  | 'description'
  | 'category'
  | 'module'
  | 'source'
  | 'tier'
  | 'maintainer'
  | 'author'
  | 'version'
  | 'license'
  | 'keywords'
  | 'url';

export type PropertyDef = DatabasePropertyDef<AppRecord, PropertyKey>;

const one = (value: string): string[] => (value ? [value] : []);

/** Every property, in the order the views list them; each is named `apps.properties.<key>`. */
export const PROPERTY_KEYS: PropertyKey[] = [
  'name', 'description', 'category', 'module', 'source', 'tier', 'maintainer', 'author', 'version', 'license',
  'keywords', 'url',
];

export type AppsSchema = DatabaseSchema<AppRecord, PropertyKey>;

/** The words the schema shows, in the page's language (`useAppsSchema`). */
export interface AppsSchemaText {
  /** A property's name. */
  property: (key: PropertyKey) => string;
  /** Where an app comes from, as the Source property shows, filters and groups it. */
  source: (source: AppSource) => string;
}

/**
 * The Apps database: filtering, search, sorting and grouping read the values a person sees
 * (the Source property's in their language).
 */
export function createAppsSchema(text: AppsSchemaText): AppsSchema {
  const properties: PropertyDef[] = [
    { key: 'name', label: text.property('name'), type: 'title', values: (r) => one(r.name) },
    { key: 'description', label: text.property('description'), type: 'text', values: (r) => one(r.description) },
    { key: 'category', label: text.property('category'), type: 'select', values: (r) => one(r.category) },
    { key: 'module', label: text.property('module'), type: 'select', values: (r) => one(r.module) },
    { key: 'source', label: text.property('source'), type: 'select', values: (r) => one(text.source(r.source)) },
    { key: 'tier', label: text.property('tier'), type: 'select', values: (r) => one(r.tier) },
    { key: 'maintainer', label: text.property('maintainer'), type: 'select', values: (r) => one(r.maintainer) },
    { key: 'author', label: text.property('author'), type: 'select', values: (r) => one(r.author) },
    { key: 'version', label: text.property('version'), type: 'text', values: (r) => one(r.version) },
    { key: 'license', label: text.property('license'), type: 'select', values: (r) => one(r.license) },
    { key: 'keywords', label: text.property('keywords'), type: 'multi', values: (r) => r.keywords.filter(Boolean) },
    { key: 'url', label: text.property('url'), type: 'url', values: (r) => one(r.url) },
  ];
  return createSchema<AppRecord, PropertyKey>(properties);
}

// ---------------------------------------------------------------------------
// Views
// ---------------------------------------------------------------------------

export type ViewType = 'gallery' | 'table' | 'list' | 'board';

export type Filter = DatabaseFilter<PropertyKey>;
export type SortRule = DatabaseSortRule<PropertyKey>;
export type ViewConfig = DatabaseViewConfig<PropertyKey, ViewType>;
export type RecordGroup = DatabaseRecordGroup<AppRecord>;

/** The layouts, in the order the view bar offers them; each is named `apps.viewTypes.<type>`. */
export const VIEW_TYPES: ViewType[] = ['gallery', 'table', 'list', 'board'];

export const DEFAULT_VISIBLE: Record<ViewType, PropertyKey[]> = {
  gallery: ['description', 'category', 'module'],
  table: ['description', 'category', 'module', 'maintainer'],
  list: ['category', 'module'],
  board: ['description', 'category'],
};

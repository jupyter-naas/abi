'use client';

import { useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { useFormatter, useTranslations } from 'next-intl';
import { Header } from '@/components/shell/header';
import { useNavText } from '@/components/shell/nav-registry';
import {
  Search, Bot, X, Cpu, Tag, CheckCircle2, AlertTriangle,
  FileText, Presentation, Table2, SquareKanban, Calendar, ExternalLink,
  LayoutGrid, GitBranch, Network, Workflow, Download, AppWindow,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import {
  peekMarketplaceConfig,
  peekMarketplaceModules,
  readMarketplaceConfig,
  readMarketplaceModules,
} from '@/lib/marketplace-lists';
import { useTenant } from '@/contexts/tenant-context';
import Link from 'next/link';
import { useWorkspaceStore } from '@/stores/workspace';
import { usePublishFeatureResource } from '@/stores/feature-pane';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

interface ModuleInfo {
  module_path: string;
  name: string;
  description: string;
  logo_url: string | null;
  category: string;
  installed: boolean;
  model: string | null;
  slug: string | null;
  agent_type: string | null;
  system_prompt_preview: string | null;
  functional: boolean;
  tier: string | null;
  maintainer: string | null;
  stripe_url: string | null;
  app_url: string | null;
}

interface ModulesResponse {
  installed: ModuleInfo[];
  available: ModuleInfo[];
}

// Marketplace config shapes (mirrors backend Pydantic models)
interface ModelPricingEntry {
  input_per_million: number;
  output_per_million: number;
  label: string;
}

interface MarketplaceUsageTier {
  label: string;
  interactions: number;
  avg_tokens: number;
  description: string;
}

interface MarketplacePricingConfig {
  maintenance_standard_usd: number;
  maintenance_early_access_usd: number;
  cta_url: string;
  enterprise_categories: string[];
  input_output_ratio: number;
}

interface MarketplaceConfig {
  pricing: MarketplacePricingConfig;
  usage_tiers: MarketplaceUsageTier[];
  model_pricing: Record<string, ModelPricingEntry>;
}

// Sensible defaults used while the config fetch is in-flight. They mirror the API's marketplace
// configuration (its tier labels and descriptions are the configuration's data, shown as received).
const DEFAULT_MARKETPLACE_CONFIG: MarketplaceConfig = {
  pricing: {
    maintenance_standard_usd: 499,
    maintenance_early_access_usd: 299,
    cta_url: 'https://naas.ai/enterprise',
    enterprise_categories: ['domain'],
    input_output_ratio: 0.6,
  },
  usage_tiers: [
    { label: 'Starter',      interactions: 50,    avg_tokens: 2_000,  description: '~2 queries/day' },
    { label: 'Professional', interactions: 300,   avg_tokens: 5_000,  description: '~10 queries/day' },
    { label: 'Scale',        interactions: 2_000, avg_tokens: 10_000, description: '~65 queries/day, team use' },
  ],
  model_pricing: {
    'gpt-4o':           { input_per_million: 2.50,  output_per_million: 10.00, label: 'GPT-4o' },
    'gpt-4o-mini':      { input_per_million: 0.15,  output_per_million: 0.60,  label: 'GPT-4o mini' },
    'gpt-4':            { input_per_million: 30.00, output_per_million: 60.00, label: 'GPT-4' },
    'gpt-3.5-turbo':    { input_per_million: 0.50,  output_per_million: 1.50,  label: 'GPT-3.5 Turbo' },
    'o1':               { input_per_million: 15.00, output_per_million: 60.00, label: 'o1' },
    'o3-mini':          { input_per_million: 1.10,  output_per_million: 4.40,  label: 'o3-mini' },
    'claude-opus':      { input_per_million: 15.00, output_per_million: 75.00, label: 'Claude Opus' },
    'claude-sonnet':    { input_per_million: 3.00,  output_per_million: 15.00, label: 'Claude Sonnet' },
    'claude-haiku':     { input_per_million: 0.25,  output_per_million: 1.25,  label: 'Claude Haiku' },
    'gemini-1.5-pro':   { input_per_million: 3.50,  output_per_million: 10.50, label: 'Gemini 1.5 Pro' },
    'gemini-1.5-flash': { input_per_million: 0.075, output_per_million: 0.30,  label: 'Gemini Flash' },
  },
};

type ArtifactType = 'all' | 'agents' | 'applications' | 'tools' | 'ontologies' | 'workflows' | 'pipelines';
type StatusFilter = 'all' | 'installed' | 'available' | 'coming-soon';

// ---------------------------------------------------------------------------
// Static metadata
// ---------------------------------------------------------------------------

const TYPE_ICONS: Record<ArtifactType, React.ReactNode> = {
  all: <LayoutGrid size={12} />,
  agents: <Bot size={12} />,
  applications: <ExternalLink size={12} />,
  tools: <FileText size={12} />,
  ontologies: <Network size={12} />,
  workflows: <Workflow size={12} />,
  pipelines: <GitBranch size={12} />,
};

const MODULE_CATEGORY_TO_TYPE: Record<string, ArtifactType> = {
  ai: 'agents',
  domain: 'agents',
  application: 'applications',
  alpha: 'applications',
  core: 'agents',
};

/** The module categories the catalog names (`marketplace.categories.<id>`); others show as they are. */
const KNOWN_CATEGORIES = ['core', 'ai', 'application', 'domain'] as const;
type KnownCategory = (typeof KNOWN_CATEGORIES)[number];
const isKnownCategory = (category: string): category is KnownCategory =>
  (KNOWN_CATEGORIES as readonly string[]).includes(category);

/** A module category's name in the page's language. */
function useCategoryLabel(): (category: string) => string {
  const t = useTranslations('marketplace.categories');
  return useMemo(() => (category: string) => (isKnownCategory(category) ? t(category) : category), [t]);
}

const CATEGORY_COLORS: Record<string, string> = {
  core: 'bg-workspace-accent/10 text-workspace-accent',
  ai: 'bg-blue-500/10 text-blue-500',
  application: 'bg-purple-500/10 text-purple-500',
  domain: 'bg-amber-500/10 text-amber-600',
};

// ---------------------------------------------------------------------------
// Pricing helpers — all driven by MarketplaceConfig from the API.
// No hardcoded fees, tiers, or model prices here.
// ---------------------------------------------------------------------------

/** Monthly prices in the page's language: "$499/mo", "~$1.2/mo", "<$0.01/mo". */
function usePrices() {
  const t = useTranslations('marketplace.pricing');
  const format = useFormatter();
  return useMemo(() => {
    const usd = (amount: number, digits: number) =>
      format.number(amount, {
        style: 'currency',
        currency: 'USD',
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
      });
    return {
      /** A fixed fee. */
      monthly: (amount: number) => t('perMonth', { amount: usd(amount, 0) }),
      /** An estimate, rounded as its size allows. */
      estimate: (amount: number) => {
        if (amount < 0.01) return t('underPerMonth', { amount: usd(0.01, 2) });
        if (amount < 1) return t('aboutPerMonth', { amount: usd(amount, 2) });
        if (amount < 10) return t('aboutPerMonth', { amount: usd(amount, 1) });
        return t('aboutPerMonth', { amount: usd(Math.round(amount), 0) });
      },
    };
  }, [t, format]);
}

function isEnterprise(mod: ModuleInfo, cfg: MarketplaceConfig): boolean {
  // Per-agent TIER field from the source file takes priority
  if (mod.tier) return mod.tier === 'enterprise';
  return cfg.pricing.enterprise_categories.includes(mod.category);
}

function llmCostForTier(
  modelKey: string,
  interactions: number,
  avgTokens: number,
  cfg: MarketplaceConfig,
): number | null {
  const entry = Object.entries(cfg.model_pricing).find(([k]) => modelKey.toLowerCase().includes(k));
  if (!entry) return null;
  const { input_per_million, output_per_million } = entry[1];
  const total = interactions * avgTokens;
  const r = cfg.pricing.input_output_ratio;
  return (total * r * input_per_million + total * (1 - r) * output_per_million) / 1_000_000;
}

const PRICE_STYLE: Record<string, string> = {
  installed:      'text-emerald-600 bg-emerald-500/10',
  enterprise:     'text-blue-600 bg-blue-500/10',
  'early-access': 'text-amber-600 bg-amber-500/10',
  community:      'text-muted-foreground bg-muted',
};

/** A price tag (`marketplace.pricing.tags.<tag>`), or a monthly ``fee``. */
type PriceTag = 'installed' | 'community' | 'comingSoon';
/** A call to action (`marketplace.pricing.cta.<id>`). */
type PriceCta = 'installed' | 'subscribe' | 'earlyAccess' | 'install' | 'open' | 'comingSoon';

type Pricing = {
  tag: PriceTag | null;
  /** Monthly fee in USD, shown instead of a tag. */
  fee?: number;
  labelStyle: string;
  cta: PriceCta;
  ctaStyle: string;
  ctaDisabled: boolean;
  ctaUrl?: string;
};

function getModulePricing(mod: ModuleInfo, cfg: MarketplaceConfig): Pricing {
  if (mod.installed) {
    return { tag: 'installed', labelStyle: PRICE_STYLE.installed, cta: 'installed', ctaStyle: 'bg-emerald-500/10 text-emerald-600 cursor-default', ctaDisabled: true };
  }
  if (isEnterprise(mod, cfg)) {
    const fee = mod.functional
      ? cfg.pricing.maintenance_standard_usd
      : cfg.pricing.maintenance_early_access_usd;
    const ctaUrl = mod.stripe_url ?? cfg.pricing.cta_url;
    if (mod.functional) {
      return { tag: null, fee, labelStyle: PRICE_STYLE.enterprise, cta: 'subscribe', ctaStyle: 'bg-blue-600 text-white hover:bg-blue-700', ctaDisabled: false, ctaUrl };
    }
    return { tag: null, fee, labelStyle: PRICE_STYLE['early-access'], cta: 'earlyAccess', ctaStyle: 'bg-amber-500 text-white hover:bg-amber-600', ctaDisabled: false, ctaUrl };
  }
  return { tag: 'community', labelStyle: PRICE_STYLE.community, cta: 'install', ctaStyle: 'bg-workspace-accent text-white hover:bg-workspace-accent/90', ctaDisabled: false };
}

function getStaticPricing(status: 'available' | 'coming-soon'): Pricing {
  if (status === 'available') {
    return { tag: 'community', labelStyle: PRICE_STYLE.community, cta: 'open', ctaStyle: 'bg-workspace-accent text-white hover:bg-workspace-accent/90', ctaDisabled: false };
  }
  return { tag: 'comingSoon', labelStyle: PRICE_STYLE.community, cta: 'comingSoon', ctaStyle: 'bg-muted text-muted-foreground cursor-not-allowed', ctaDisabled: true };
}

/** A pricing's tag and call to action in the page's language. */
function usePricingText() {
  const t = useTranslations('marketplace.pricing');
  const prices = usePrices();
  return useMemo(
    () => ({
      label: (pricing: Pricing) => (pricing.tag ? t(`tags.${pricing.tag}`) : prices.monthly(pricing.fee ?? 0)),
      cta: (pricing: Pricing) => t(`cta.${pricing.cta}`),
    }),
    [t, prices],
  );
}


// Full TCO breakdown shown in the ID Card panel.
// Separates maintenance fee (fixed, to Naas) from LLM token costs (variable, to model provider).
/** What the maintenance fee covers (`marketplace.tco.covers.<id>`). */
const RETAINER_ITEMS = ['engineer', 'migration', 'regulatory', 'integrations', 'ontology', 'regression'] as const;

function TcoBadge({ mod, cfg }: { mod: ModuleInfo; cfg: MarketplaceConfig }) {
  const t = useTranslations('marketplace.tco');
  const tCommon = useTranslations('common');
  const tPricing = useTranslations('marketplace.pricing');
  const prices = usePrices();
  const ent = isEnterprise(mod, cfg);
  const hasModel = !!mod.model;
  if (!ent && !hasModel) return null;

  const modelEntry = mod.model
    ? Object.entries(cfg.model_pricing).find(([k]) => mod.model!.toLowerCase().includes(k))
    : null;
  const modelLabel = modelEntry ? modelEntry[1].label : mod.model;
  const maintenance = ent
    ? (mod.functional ? cfg.pricing.maintenance_standard_usd : cfg.pricing.maintenance_early_access_usd)
    : 0;

  return (
    <div className="border bg-muted/30 p-3 space-y-3">
      <div className="flex items-center justify-between">
        <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{t('title')}</p>
        <span className={cn('px-2 py-0.5 text-xs font-medium', ent ? 'bg-blue-500/10 text-blue-600' : 'bg-muted text-muted-foreground')}>
          {ent ? t('enterprise') : tPricing('tags.community')}
        </span>
      </div>

      {/* Row 1: Maintenance fee — fixed, paid to Naas */}
      {ent && (
        <div className="space-y-1">
          <div className="flex justify-between items-baseline text-xs">
            <span className="text-muted-foreground">{t('maintenance')}</span>
            <span className="font-semibold text-foreground tabular-nums">{prices.monthly(maintenance)}</span>
          </div>
          <p className="text-xs text-muted-foreground/60">{t('maintenanceHint')}</p>
        </div>
      )}

      {/* Row 2: LLM token cost — variable, paid to model provider */}
      {hasModel && (
        <div className="space-y-1.5">
          <div className="flex justify-between items-baseline text-xs">
            <span className="text-muted-foreground">{t('llmCost')}</span>
            <span className="font-medium text-muted-foreground italic">{t('variesWithUsage')}</span>
          </div>
          <p className="text-xs text-muted-foreground/60">
            {modelLabel ? t('paidToModelProvider', { model: modelLabel }) : t('paidToProvider')}
          </p>
          <div className="border divide-y text-xs">
            <div className={cn('grid px-2 py-1.5 bg-muted/40 text-muted-foreground font-medium', ent ? 'grid-cols-4' : 'grid-cols-3')}>
              <span>{tCommon('tier')}</span>
              <span className="text-center">{t('columns.queries')}</span>
              <span className="text-end">{t('columns.llmCost')}</span>
              {ent && <span className="text-end text-blue-600">{t('columns.tco')}</span>}
            </div>
            {cfg.usage_tiers.map(({ label, interactions, avg_tokens, description }) => {
              const llmCost = mod.model ? llmCostForTier(mod.model, interactions, avg_tokens, cfg) : null;
              const tco = ent && llmCost !== null ? maintenance + llmCost : null;
              return (
                <div key={label} className={cn('grid px-2 py-1.5', ent ? 'grid-cols-4' : 'grid-cols-3')}>
                  <span className="font-medium text-foreground">{label}</span>
                  <span className="text-center text-muted-foreground/80">{description}</span>
                  <span className="text-end tabular-nums text-muted-foreground">
                    {llmCost !== null ? prices.estimate(llmCost) : t('notAvailable')}
                  </span>
                  {ent && (
                    <span className="text-end tabular-nums font-semibold text-blue-600">
                      {tco !== null ? prices.estimate(tco) : prices.monthly(maintenance)}
                    </span>
                  )}
                </div>
              );
            })}
          </div>
          {ent && (
            <p className="text-xs text-muted-foreground/60">
              {mod.functional
                ? t('formula', { maintenance: prices.monthly(maintenance) })
                : t('formulaEarlyAccess', {
                    maintenance: prices.monthly(maintenance),
                    standard: prices.monthly(cfg.pricing.maintenance_standard_usd),
                  })}
            </p>
          )}
        </div>
      )}

      {/* What the maintenance fee covers */}
      {ent && (
        <div className="border-t pt-2.5 space-y-1.5">
          <p className="text-xs font-semibold text-foreground">{t('coversTitle')}</p>
          <ul className="space-y-1 text-xs text-muted-foreground">
            {RETAINER_ITEMS.map((item) => (
              <li key={item} className="flex items-start gap-1.5">
                <span className="mt-0.5 text-blue-500 shrink-0">+</span>
                <span>{t(`covers.${item}`)}</span>
              </li>
            ))}
          </ul>
          <p className="text-xs text-muted-foreground/60 pt-0.5">{t('retainerNote')}</p>
        </div>
      )}
      {!ent && (
        <p className="text-xs text-muted-foreground/60 border-t pt-2">
          {t('communityNote')}
        </p>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Static artifacts
// ---------------------------------------------------------------------------

interface StaticArtifact {
  id: string;
  /** A built-in tile's name and description come from `marketplace.artifacts.<id>`; an external app's are its own. */
  name: string;
  description: string;
  icon: React.ReactNode;
  type: ArtifactType;
  status: 'available' | 'coming-soon';
  url?: string;
  /** In-workspace route suffix, e.g. `/sheets` (Closes #1254 marketplace tile). */
  nexusHref?: string;
}

/** The built-in tiles; each one's name and description are `marketplace.artifacts.<id>`. */
type BuiltInArtifactId =
  | 'docs'
  | 'slides'
  | 'sheets'
  | 'board'
  | 'calendar'
  | 'ontologies-community'
  | 'workflows-templates'
  | 'pipelines-blueprints';

const STATIC_ARTIFACTS: (Omit<StaticArtifact, 'name' | 'description'> & { id: BuiltInArtifactId })[] = [
  { id: 'docs', icon: <FileText size={22} />, type: 'applications', status: 'coming-soon' },
  { id: 'slides', icon: <Presentation size={22} />, type: 'applications', status: 'coming-soon' },
  { id: 'sheets', icon: <Table2 size={22} />, type: 'applications', status: 'available', nexusHref: '/sheets' },
  { id: 'board', icon: <SquareKanban size={22} />, type: 'applications', status: 'coming-soon' },
  { id: 'calendar', icon: <Calendar size={22} />, type: 'applications', status: 'coming-soon' },
  { id: 'ontologies-community', icon: <Network size={22} />, type: 'ontologies', status: 'coming-soon' },
  { id: 'workflows-templates', icon: <Workflow size={22} />, type: 'workflows', status: 'coming-soon' },
  { id: 'pipelines-blueprints', icon: <GitBranch size={22} />, type: 'pipelines', status: 'coming-soon' },
];

// ---------------------------------------------------------------------------
// Module avatar
// ---------------------------------------------------------------------------

function ModuleAvatar({ mod, className, imgClassName }: { mod: ModuleInfo; className?: string; imgClassName?: string }) {
  const [imgFailed, setImgFailed] = useState(false);
  const isPortrait = mod.category === 'domain';
  return (
    <div className={cn('relative overflow-hidden bg-muted', className)}>
      {mod.logo_url && !imgFailed ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img
          src={mod.logo_url}
          alt={mod.name}
          className={cn(isPortrait ? 'h-full w-full object-cover object-top' : 'max-h-full max-w-full object-contain', imgClassName)}
          onError={() => setImgFailed(true)}
        />
      ) : (
        <div className="flex h-full w-full items-center justify-center">
          <Bot size={36} className="text-muted-foreground/30" />
        </div>
      )}
      {isPortrait && mod.logo_url && !imgFailed && (
        <div className="pointer-events-none absolute inset-x-0 bottom-0 h-10 bg-gradient-to-t from-black/20 to-transparent" />
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Module card
// ---------------------------------------------------------------------------

function ModuleCard({ mod, onClick, cfg }: { mod: ModuleInfo; onClick: () => void; cfg: MarketplaceConfig }) {
  const isPortrait = mod.category === 'domain';
  const pricing = getModulePricing(mod, cfg);
  const pricingText = usePricingText();
  const categoryLabel = useCategoryLabel();

  return (
    // Whole card is clickable; CTA button stops propagation to avoid double-firing
    <div
      role="button"
      tabIndex={0}
      onClick={onClick}
      onKeyDown={(e) => e.key === 'Enter' && onClick()}
      className="glass-card flex flex-col overflow-hidden cursor-pointer transition-all hover:border-primary/30 hover:-translate-y-0.5 hover:shadow-md focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
    >
      <ModuleAvatar
        mod={mod}
        className={cn('w-full', isPortrait ? 'h-44' : 'flex h-32 items-center justify-center p-6')}
      />

      <div className="flex flex-1 flex-col gap-2 p-4">
        <h3 className="line-clamp-1 font-semibold leading-tight">{mod.name}</h3>
        <span className={cn('self-start px-2 py-0.5 text-xs font-medium', CATEGORY_COLORS[mod.category] ?? 'bg-muted text-muted-foreground')}>
          {categoryLabel(mod.category)}
        </span>
        <p dir="auto" className="line-clamp-2 flex-1 text-xs text-muted-foreground own-direction">
          {mod.description || mod.module_path}
        </p>

        {/* Pricing + CTA — CTA stops propagation so it doesn't re-open the panel */}
        <div className="flex items-center justify-between gap-2 pt-1 border-t border-border/50 mt-1">
          <span className={cn('px-2 py-0.5 text-xs font-medium tabular-nums', pricing.labelStyle)}>
            {pricingText.label(pricing)}
          </span>
          {pricing.ctaUrl && !pricing.ctaDisabled ? (
            <a
              href={pricing.ctaUrl}
              target="_blank"
              rel="noopener noreferrer"
              onClick={(e) => e.stopPropagation()}
              className={cn(
                'flex items-center gap-1 px-3 py-1 text-xs font-semibold transition-colors',
                pricing.ctaStyle,
              )}
            >
              <ExternalLink size={11} />
              {pricingText.cta(pricing)}
            </a>
          ) : (
            <button
              disabled={pricing.ctaDisabled}
              onClick={(e) => e.stopPropagation()}
              className={cn(
                'flex items-center gap-1 px-3 py-1 text-xs font-semibold transition-colors',
                pricing.ctaStyle,
              )}
            >
              {!pricing.ctaDisabled && <Download size={11} />}
              {pricingText.cta(pricing)}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Static artifact card
// ---------------------------------------------------------------------------

function StaticCard({
  artifact,
  workspaceId,
}: {
  artifact: StaticArtifact;
  workspaceId: string | null;
}) {
  const pricing = getStaticPricing(artifact.status);
  const pricingText = usePricingText();

  const inner = (
    <div className={cn('glass-card flex flex-col gap-3 p-5 transition-all h-full', artifact.status === 'available' ? 'hover:border-workspace-accent hover:shadow-md' : 'opacity-60')}>
      <div className="flex h-11 w-11 items-center justify-center bg-workspace-accent/10 text-workspace-accent">
        {artifact.icon}
      </div>
      <div className="flex-1">
        <h3 className="font-semibold leading-tight">{artifact.name}</h3>
        <p className="mt-1 text-sm text-muted-foreground leading-relaxed">{artifact.description}</p>
      </div>
      {/* Pricing + CTA */}
      <div className="flex items-center justify-between gap-2 pt-2 border-t border-border/50">
        <span className={cn('px-2 py-0.5 text-xs font-medium', pricing.labelStyle)}>
          {pricingText.label(pricing)}
        </span>
        <button
          disabled={pricing.ctaDisabled}
          className={cn('flex items-center gap-1 px-3 py-1 text-xs font-semibold transition-colors', pricing.ctaStyle)}
        >
          {artifact.status === 'available' && <ExternalLink size={11} />}
          {pricingText.cta(pricing)}
        </button>
      </div>
    </div>
  );

  if (artifact.status === 'available' && artifact.nexusHref && workspaceId) {
    return (
      <a href={`/workspace/${workspaceId}${artifact.nexusHref}`} className="h-full block">
        {inner}
      </a>
    );
  }
  if (artifact.status === 'available' && artifact.url) {
    return <a href={artifact.url} target="_blank" rel="noreferrer noopener" className="h-full block">{inner}</a>;
  }
  return inner;
}

// ---------------------------------------------------------------------------
// External app card (from tenant config)
// ---------------------------------------------------------------------------

function ExternalAppCard({ app }: { app: { name: string; url: string; description?: string | null; icon_emoji?: string | null } }) {
  const t = useTranslations('marketplace.pricing');
  const tCommon = useTranslations('common');
  return (
    <a href={app.url} target="_blank" rel="noreferrer noopener">
      <div className="glass-card flex flex-col gap-3 p-5 transition-all hover:border-workspace-accent hover:shadow-md">
        <div className="flex h-11 w-11 items-center justify-center bg-workspace-accent/10 text-2xl">
          {app.icon_emoji ?? <ExternalLink size={22} className="text-workspace-accent" />}
        </div>
        <div className="flex-1">
          <h3 className="font-semibold leading-tight">{app.name}</h3>
          {app.description && <p dir="auto" className="mt-1 text-sm text-muted-foreground leading-relaxed own-direction">{app.description}</p>}
        </div>
        <div className="flex items-center justify-between gap-2 pt-2 border-t border-border/50">
          <span className="px-2 py-0.5 text-xs font-medium bg-muted text-muted-foreground">{t('tags.free')}</span>
          <button className="flex items-center gap-1 px-3 py-1 text-xs font-semibold bg-workspace-accent text-white hover:bg-workspace-accent/90 transition-colors">
            <ExternalLink size={11} /> {tCommon('open')}
          </button>
        </div>
      </div>
    </a>
  );
}

// ---------------------------------------------------------------------------
// Agent ID Card panel
// ---------------------------------------------------------------------------

function AgentIdCard({ mod, onClose, cfg, workspaceId }: { mod: ModuleInfo; onClose: () => void; cfg: MarketplaceConfig; workspaceId: string | null }) {
  const isPortrait = mod.category === 'domain';
  const pricing = getModulePricing(mod, cfg);
  const pricingText = usePricingText();
  const categoryLabel = useCategoryLabel();
  const t = useTranslations('marketplace.idCard');
  const tc = useTranslations('common');

  return (
    <>
      <div className="fixed inset-0 z-40 bg-black/20 backdrop-blur-sm" onClick={onClose} />
      <div className="fixed bottom-0 end-0 top-[var(--top-banners-height,0px)] z-50 flex w-full max-w-md flex-col bg-background shadow-2xl border-s">
        <div className="flex items-center justify-between border-b px-5 py-4">
          <span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{t('title')}</span>
          <button onClick={onClose} aria-label={tc('close')} className="p-1 text-muted-foreground hover:bg-muted hover:text-foreground">
            <X size={16} />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto">
          <ModuleAvatar
            mod={mod}
            className={cn('w-full', isPortrait ? 'h-64' : 'flex h-44 items-center justify-center p-10')}
          />

          <div className="space-y-4 p-5">
            {/* Name + status */}
            <div className="flex items-start justify-between gap-3">
              <div>
                <h2 className="text-xl font-bold">{mod.name}</h2>
                {mod.slug && <p className="mt-0.5 font-mono text-xs text-muted-foreground">{mod.slug}</p>}
              </div>
              <div className="flex flex-col items-end gap-1.5">
                {mod.installed && (
                  <span className="flex items-center gap-1 px-2.5 py-0.5 text-xs font-medium bg-emerald-500/10 text-emerald-600">
                    <CheckCircle2 size={11} /> {tc('installed')}
                  </span>
                )}
                {!mod.functional && (
                  <span className="flex items-center gap-1 px-2.5 py-0.5 text-xs font-medium bg-amber-500/10 text-amber-600">
                    <AlertTriangle size={11} /> {t('notFunctional')}
                  </span>
                )}
              </div>
            </div>

            {/* Badges */}
            <div className="flex flex-wrap gap-2">
              <span className={cn('px-2.5 py-0.5 text-xs font-medium', CATEGORY_COLORS[mod.category] ?? 'bg-muted text-muted-foreground')}>
                <Tag size={10} className="me-1 inline" />
                {categoryLabel(mod.category)}
              </span>
              {mod.agent_type && (
                <span className="bg-muted px-2.5 py-0.5 text-xs font-medium text-muted-foreground">{mod.agent_type}</span>
              )}
              {mod.model && (
                <span className="flex items-center gap-1 bg-blue-500/10 px-2.5 py-0.5 text-xs font-medium text-blue-600">
                  <Cpu size={10} /> {mod.model}
                </span>
              )}
            </div>

            {/* Description */}
            {mod.description && (
              <p dir="auto" className="text-sm leading-relaxed text-muted-foreground own-direction">{mod.description}</p>
            )}

            {/* System prompt */}
            {mod.system_prompt_preview && (
              <div className="border bg-muted/40 p-3">
                <p className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">{t('systemPrompt')}</p>
                <p className="text-xs leading-relaxed text-foreground/80">{mod.system_prompt_preview}</p>
              </div>
            )}

            {/* TCO estimate */}
            <TcoBadge mod={mod} cfg={cfg} />

            {/* Module path */}
            <div className="border bg-muted/30 p-3 space-y-1.5">
              <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{tc('module')}</p>
              <p className="break-all font-mono text-xs text-muted-foreground">{mod.module_path}</p>
            </div>

            {/* CTA */}
            {pricing.ctaUrl && !pricing.ctaDisabled ? (
              <a
                href={pricing.ctaUrl}
                target="_blank"
                rel="noopener noreferrer"
                className={cn('w-full py-2.5 text-sm font-semibold transition-colors flex items-center justify-center gap-2', pricing.ctaStyle)}
              >
                <ExternalLink size={14} />
                {pricingText.cta(pricing)}
              </a>
            ) : (
              <button
                disabled={pricing.ctaDisabled}
                className={cn('w-full py-2.5 text-sm font-semibold transition-colors flex items-center justify-center gap-2', pricing.ctaStyle)}
              >
                {!pricing.ctaDisabled && <Download size={14} />}
                {pricingText.cta(pricing)}
              </button>
            )}

            {/* Open in Apps — only for installed modules that have a launchable app */}
            {mod.installed && mod.app_url && workspaceId && (
              <Link
                href={`/workspace/${workspaceId}/apps?open=${encodeURIComponent(mod.module_path)}`}
                className="flex w-full items-center justify-center gap-2 py-2.5 text-sm font-semibold border border-workspace-accent/40 text-workspace-accent hover:bg-workspace-accent/10 transition-colors"
              >
                <AppWindow size={14} />
                {t('openInApps')}
              </Link>
            )}
          </div>
        </div>
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

const ALL_TYPES: ArtifactType[] = ['all', 'agents', 'applications', 'tools', 'ontologies', 'workflows', 'pipelines'];
const STATUS_FILTERS: StatusFilter[] = ['all', 'installed', 'available', 'coming-soon'];

export default function MarketplacePage() {
  const searchParams = useSearchParams();
  const tenant = useTenant();
  const { currentWorkspaceId } = useWorkspaceStore();
  const t = useTranslations('marketplace');
  const nav = useNavText();
  const categoryLabel = useCategoryLabel();

  const [typeFilter, setTypeFilter] = useState<ArtifactType>(() => {
    const type = searchParams?.get('type') as ArtifactType | null;
    return type && ALL_TYPES.includes(type) ? type : 'all';
  });
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all');
  const [search, setSearch] = useState('');
  // The modules held for the workspace show at once (no spinner); the effect reads them when old.
  const [data, setData] = useState<ModulesResponse | null>(
    () => peekMarketplaceModules<ModulesResponse>(currentWorkspaceId ?? '')?.data ?? null,
  );
  const [mktCfg, setMktCfg] = useState<MarketplaceConfig>(
    () =>
      peekMarketplaceConfig<{ config?: MarketplaceConfig }>(currentWorkspaceId ?? '')?.data?.config ??
      DEFAULT_MARKETPLACE_CONFIG,
  );
  const [loading, setLoading] = useState(() => !peekMarketplaceModules(currentWorkspaceId ?? ''));
  const [error, setError] = useState<string | null>(null);
  const [selectedMod, setSelectedMod] = useState<ModuleInfo | null>(null);
  // The module detail open here rides into the Marketplace agent's pane.
  usePublishFeatureResource(
    selectedMod
      ? { feature: 'marketplace', kind: 'module', id: selectedMod.module_path, label: selectedMod.name }
      : null,
  );

  useEffect(() => {
    const type = searchParams?.get('type') as ArtifactType | null;
    if (type && ALL_TYPES.includes(type)) setTypeFilter(type);
  }, [searchParams]);

  useEffect(() => {
    if (!currentWorkspaceId) return;
    let live = true;
    const held = peekMarketplaceModules<ModulesResponse>(currentWorkspaceId);
    const heldConfig = peekMarketplaceConfig<{ config?: MarketplaceConfig }>(currentWorkspaceId);
    // Another workspace's modules are never shown; the ones held for this one are, at once.
    setData(held?.data ?? null);
    setMktCfg(heldConfig?.data?.config ?? DEFAULT_MARKETPLACE_CONFIG);
    setLoading(!held);
    if (held?.fresh && heldConfig?.fresh) return;
    Promise.all([
      readMarketplaceModules(currentWorkspaceId).then((r) => (r.ok ? r.json() : Promise.reject(r.statusText))),
      readMarketplaceConfig(currentWorkspaceId).then((r) => (r.ok ? r.json() : null)),
    ])
      .then(([modules, cfgRes]: [ModulesResponse, { config: MarketplaceConfig } | null]) => {
        if (!live) return;
        setData(modules);
        if (cfgRes?.config) setMktCfg(cfgRes.config);
      })
      .catch((e) => {
        if (live && !held) setError(String(e));
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    return () => {
      live = false;
    };
  }, [currentWorkspaceId]);

  const allModules = useMemo<ModuleInfo[]>(() => {
    if (!data) return [];
    const map = new Map<string, ModuleInfo>();
    for (const m of data.available) map.set(m.module_path, m);
    for (const m of data.installed) map.set(m.module_path, { ...map.get(m.module_path) ?? m, installed: true });
    return Array.from(map.values());
  }, [data]);

  const tenantArtifacts = useMemo<StaticArtifact[]>(() =>
    tenant.apps.map((app) => ({
      id: `external-${app.url}`,
      name: app.name,
      description: app.description ?? '',
      icon: app.icon_emoji ? <span className="text-2xl">{app.icon_emoji}</span> : <ExternalLink size={22} />,
      type: 'applications' as ArtifactType,
      status: 'available' as const,
      url: app.url,
    })),
  [tenant.apps]);

  const builtInArtifacts = useMemo<StaticArtifact[]>(
    () =>
      STATIC_ARTIFACTS.map((artifact) => ({
        ...artifact,
        name: t(`artifacts.${artifact.id}.name`),
        description: t(`artifacts.${artifact.id}.description`),
      })),
    [t],
  );
  const allStatic = useMemo(() => [...tenantArtifacts, ...builtInArtifacts], [tenantArtifacts, builtInArtifacts]);

  const typeCounts = useMemo(() => {
    const counts: Partial<Record<ArtifactType, number>> = {};
    for (const m of allModules) {
      const type = MODULE_CATEGORY_TO_TYPE[m.category] ?? 'agents';
      counts[type] = (counts[type] ?? 0) + 1;
    }
    for (const s of allStatic) {
      counts[s.type] = (counts[s.type] ?? 0) + 1;
    }
    counts.all = allModules.length + allStatic.length;
    return counts;
  }, [allModules, allStatic]);

  const filteredModules = useMemo(() => allModules.filter((m) => {
    const type = MODULE_CATEGORY_TO_TYPE[m.category] ?? 'agents';
    if (typeFilter !== 'all' && type !== typeFilter) return false;
    if (statusFilter === 'installed' && !m.installed) return false;
    if (statusFilter === 'available' && m.installed) return false;
    if (statusFilter === 'coming-soon') return false;
    if (search) {
      const q = search.toLowerCase();
      if (!m.name.toLowerCase().includes(q) && !m.description.toLowerCase().includes(q)) return false;
    }
    return true;
  }), [allModules, typeFilter, statusFilter, search]);

  const filteredStatic = useMemo(() => allStatic.filter((s) => {
    if (typeFilter !== 'all' && s.type !== typeFilter) return false;
    if (statusFilter === 'installed') return false;
    if (statusFilter === 'available' && s.status !== 'available') return false;
    if (statusFilter === 'coming-soon' && s.status !== 'coming-soon') return false;
    if (search) {
      const q = search.toLowerCase();
      if (!s.name.toLowerCase().includes(q) && !s.description.toLowerCase().includes(q)) return false;
    }
    return true;
  }), [allStatic, typeFilter, statusFilter, search]);

  const groupedModules = useMemo(() => {
    if (typeFilter !== 'all') return { '': filteredModules };
    return filteredModules.reduce<Record<string, ModuleInfo[]>>((acc, m) => {
      const key = categoryLabel(m.category);
      (acc[key] ??= []).push(m);
      return acc;
    }, {});
  }, [filteredModules, typeFilter, categoryLabel]);

  const groupedStatic = useMemo(() => {
    if (typeFilter !== 'all') return { '': filteredStatic };
    return filteredStatic.reduce<Record<string, StaticArtifact[]>>((acc, s) => {
      const key = t(`types.${s.type}`);
      (acc[key] ??= []).push(s);
      return acc;
    }, {});
  }, [filteredStatic, typeFilter, t]);

  const totalResults = filteredModules.length + filteredStatic.length;

  return (
    <div className="flex h-full flex-col">
      <Header title={nav.label('marketplace')} subtitle={t('page.subtitle')} />

      <div className="flex-1 overflow-auto">
        <div className="p-6 space-y-5">

          {/* Search */}
          <div className="relative max-w-2xl">
            <Search size={15} className="absolute start-3.5 top-1/2 -translate-y-1/2 text-muted-foreground" />
            <input
              type="text"
              placeholder={t('page.searchPlaceholder')}
              aria-label={t('page.searchPlaceholder')}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="h-10 w-full border bg-background ps-10 pe-4 text-sm shadow-sm focus:outline-none focus:ring-2 focus:ring-primary/20"
            />
          </div>

          {/* Filters */}
          <div className="flex flex-wrap items-center gap-2">
            {/* Type pills */}
            {ALL_TYPES.map((type) => (
              <button
                key={type}
                onClick={() => setTypeFilter(type)}
                className={cn(
                  'flex items-center gap-1.5 border px-3 py-1.5 text-xs font-medium transition-colors',
                  typeFilter === type
                    ? 'border-workspace-accent bg-workspace-accent text-white'
                    : 'border-transparent bg-muted text-muted-foreground hover:text-foreground',
                )}
              >
                {TYPE_ICONS[type]}
                {t(`types.${type}`)}
                {typeCounts[type] !== undefined && (
                  <span className={cn('px-1.5 py-0.5 text-xs tabular-nums', typeFilter === type ? 'bg-white/20' : 'bg-background')}>
                    {typeCounts[type]}
                  </span>
                )}
              </button>
            ))}

            <div className="mx-1 h-5 w-px bg-border" />

            {/* Status pills */}
            {STATUS_FILTERS.map((s) => (
              <button
                key={s}
                onClick={() => setStatusFilter(s)}
                className={cn(
                  'border px-3 py-1.5 text-xs font-medium transition-colors',
                  statusFilter === s
                    ? 'border-foreground bg-foreground text-background'
                    : 'border-transparent bg-muted text-muted-foreground hover:text-foreground',
                )}
              >
                {t(`status.${s}`)}
              </button>
            ))}
          </div>

          {/* States */}
          {loading && (
            <div className="flex items-center justify-center py-20 text-muted-foreground">
              <LayoutGrid size={20} className="me-2 animate-pulse" /> {t('page.loading')}
            </div>
          )}
          {error && (
            <div className="border border-destructive/30 bg-destructive/10 p-4 text-sm text-destructive">
              {t('page.loadFailed', { error })}
            </div>
          )}
          {!loading && !error && totalResults === 0 && (
            <p className="py-12 text-center text-sm text-muted-foreground">{t('page.noMatch')}</p>
          )}

          {/* Grid */}
          {!loading && !error && totalResults > 0 && (
            <div className="space-y-10">
              {Object.entries(groupedModules)
                .filter(([, mods]) => mods.length > 0)
                .sort(([a], [b]) => a.localeCompare(b))
                .map(([label, mods]) => (
                  <section key={label || 'modules'}>
                    {label && (
                      <h2 className="mb-3 text-sm font-semibold uppercase tracking-wide text-muted-foreground">{label}</h2>
                    )}
                    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                      {mods.map((mod) => (
                        <ModuleCard key={mod.module_path} mod={mod} onClick={() => setSelectedMod(mod)} cfg={mktCfg} />
                      ))}
                    </div>
                  </section>
                ))}

              {Object.entries(groupedStatic)
                .filter(([, items]) => items.length > 0)
                .sort(([a], [b]) => a.localeCompare(b))
                .map(([label, items]) => (
                  <section key={label || 'static'}>
                    {label && (
                      <h2 className="mb-3 text-sm font-semibold uppercase tracking-wide text-muted-foreground">{label}</h2>
                    )}
                    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                      {items.map((artifact) =>
                        artifact.id.startsWith('external-') ? (
                          <ExternalAppCard
                            key={artifact.id}
                            app={{ name: artifact.name, url: artifact.url ?? '#', description: artifact.description }}
                          />
                        ) : (
                          <StaticCard key={artifact.id} artifact={artifact} workspaceId={currentWorkspaceId} />
                        ),
                      )}
                    </div>
                  </section>
                ))}
            </div>
          )}
        </div>
      </div>

      {selectedMod && (
        <AgentIdCard mod={selectedMod} onClose={() => setSelectedMod(null)} cfg={mktCfg} workspaceId={currentWorkspaceId} />
      )}
    </div>
  );
}

'use client';

import { useState, useEffect } from 'react';
import { useParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { CreditCard, Check, Zap, Building2, Sparkles, AlertCircle, X } from 'lucide-react';
import { cn } from '@/lib/utils';
import { OrgSettingsPageHeader } from '../components/org-settings-page-header';
import { buttonVariants } from '@/components/ui/button';
import '../components/org-settings-components.css';
import './billing.css';

type PlanId = 'free' | 'pro' | 'enterprise';
type PlanFeature =
  | 'oneWorkspace'
  | 'aiMessages100'
  | 'communitySupport'
  | 'basicIntegrations'
  | 'fiveWorkspaces'
  | 'unlimitedMessages'
  | 'prioritySupport'
  | 'allIntegrations'
  | 'apiAccess'
  | 'customAgents'
  | 'unlimitedWorkspaces'
  | 'unlimitedEverything'
  | 'dedicatedSupport'
  | 'customIntegrations'
  | 'ssoSaml'
  | 'onPremise'
  | 'sla';

/** The plans; their name, price, period and description are `settings.organization.billing.plans.<id>`,
 *  their features `settings.organization.billing.features.<feature>`. */
const plans: { id: PlanId; features: PlanFeature[]; icon: typeof Sparkles; popular?: boolean }[] = [
  {
    id: 'free',
    features: ['oneWorkspace', 'aiMessages100', 'communitySupport', 'basicIntegrations'],
    icon: Sparkles,
  },
  {
    id: 'pro',
    features: ['fiveWorkspaces', 'unlimitedMessages', 'prioritySupport', 'allIntegrations', 'apiAccess', 'customAgents'],
    icon: Zap,
    popular: true,
  },
  {
    id: 'enterprise',
    features: [
      'unlimitedWorkspaces',
      'unlimitedEverything',
      'dedicatedSupport',
      'customIntegrations',
      'ssoSaml',
      'onPremise',
      'sla',
    ],
    icon: Building2,
  },
];

export default function OrganizationBillingPage() {
  const params = useParams();
  const orgId = params.orgId as string;
  const t = useTranslations('settings.organization.billing');
  const [currentPlan, setCurrentPlan] = useState<string>('free');
  const [usage, setUsage] = useState<{ used: number; limit: number } | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Fetch billing info
  useEffect(() => {
    const fetchBillingInfo = async () => {
      if (!orgId) return;
      
      try {
        const { authFetch } = await import('@/stores/auth');
        const response = await authFetch(`/api/organizations/${orgId}/billing`);
        
        if (!response.ok) {
          const data = await response.json();
          // Don't show error for "not implemented" message
          if (response.status === 501) {
            console.log('Billing not implemented yet:', data.detail);
            return;
          }
          throw new Error(data.detail || t('fetchFailed'));
        }
        
        const data = await response.json();
        setCurrentPlan(data.plan || 'free');
        setUsage(data.usage);
      } catch (err: any) {
        console.error('Failed to fetch billing:', err);
      }
    };

    fetchBillingInfo();
  }, [orgId, t]);

  const handleUpgrade = async (planId: string) => {
    if (!orgId) return;
    
    setLoading(true);
    setError(null);
    
    try {
      const { authFetch } = await import('@/stores/auth');
      const response = await authFetch(`/api/organizations/${orgId}/billing/upgrade`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ plan: planId }),
      });
      
      if (!response.ok) {
        const data = await response.json();
        throw new Error(data.detail || t('upgradeFailed'));
      }
      
      // Success - refresh billing info
      setCurrentPlan(planId);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  const handleAddPaymentMethod = async () => {
    if (!orgId) return;
    
    setLoading(true);
    setError(null);
    
    try {
      const { authFetch } = await import('@/stores/auth');
      const response = await authFetch(`/api/organizations/${orgId}/billing/payment-method`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      });
      
      if (!response.ok) {
        const data = await response.json();
        throw new Error(data.detail || t('paymentFailed'));
      }
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="org-settings-billing-page">
      <OrgSettingsPageHeader
        title={t('title')}
        subtitle={t('subtitle')}
      />

      {/* Error Alert */}
      {error && (
        <div className="border border-destructive/30 bg-destructive/10 p-4">
          <div className="flex items-start justify-between gap-3">
            <div className="flex items-start gap-3">
              <AlertCircle className="mt-0.5 h-5 w-5 text-destructive" />
              <div>
                <p className="font-medium text-destructive">{t('unavailable')}</p>
                <p className="mt-1 text-sm text-destructive/90">{error}</p>
              </div>
            </div>
            <button
              onClick={() => setError(null)}
              className="text-destructive hover:text-destructive/80"
            >
              <X size={18} />
            </button>
          </div>
        </div>
      )}

      {/* Current plan */}
      <div className=" border bg-card p-6">
        <div className="flex items-center justify-between">
          <div>
            <p className="text-sm text-muted-foreground">{t('currentPlan')}</p>
            <h3 className="text-2xl font-bold capitalize">{plans.some((plan) => plan.id === currentPlan) ? t(`plans.${currentPlan as PlanId}.name`) : currentPlan}</h3>
          </div>
          {usage && (
            <div className="text-right">
              <p className="text-sm text-muted-foreground">{t('usage')}</p>
              <p className="text-lg font-semibold">
                {t('usageValue', { used: usage.used, limit: usage.limit })}
              </p>
            </div>
          )}
        </div>
        {usage && (
          <div className="mt-4 h-2 bg-secondary">
            <div
              className="h-2 bg-primary"
              style={{ width: `${(usage.used / usage.limit) * 100}%` }}
            />
          </div>
        )}
      </div>

      {/* Plans */}
      <div>
        <h3 className="mb-4 font-semibold">{t('available')}</h3>
        <div className="grid gap-4 md:grid-cols-3">
          {plans.map((plan) => {
            const Icon = plan.icon;
            const isCurrent = plan.id === currentPlan;
            return (
              <div
                key={plan.id}
                className={cn(
                  'relative border bg-card p-6',
                  plan.popular && 'border-primary',
                  isCurrent && 'ring-2 ring-primary'
                )}
              >
                {plan.popular && (
                  <span className="absolute -top-3 left-4 bg-primary px-3 py-1 text-xs font-medium text-primary-foreground">
                    {t('popular')}
                  </span>
                )}
                <div className="mb-4 flex items-center gap-3">
                  <div className="flex h-10 w-10 items-center justify-center bg-primary/10 text-primary">
                    <Icon size={20} />
                  </div>
                  <div>
                    <h4 className="font-semibold">{t(`plans.${plan.id}.name`)}</h4>
                    <p className="text-xs text-muted-foreground">
                      {t(`plans.${plan.id}.description`)}
                    </p>
                  </div>
                </div>
                <div className="mb-4">
                  <span className="text-3xl font-bold">{t(`plans.${plan.id}.price`)}</span>
                  <span className="text-muted-foreground">{t(`plans.${plan.id}.period`)}</span>
                </div>
                <ul className="mb-6 space-y-2">
                  {plan.features.map((feature) => (
                    <li
                      key={feature}
                      className="flex items-center gap-2 text-sm"
                    >
                      <Check size={16} className="text-primary" />
                      {t(`features.${feature}`)}
                    </li>
                  ))}
                </ul>
                <button
                  onClick={() => handleUpgrade(plan.id)}
                  disabled={isCurrent || loading}
                  className={cn(
                    buttonVariants({ variant: isCurrent ? 'secondary' : 'primary' }),
                    'w-full',
                    isCurrent && 'text-muted-foreground'
                  )}
                >
                  {isCurrent ? t('currentPlan') : loading ? t('processing') : t('upgrade')}
                </button>
              </div>
            );
          })}
        </div>
      </div>

      {/* Payment method */}
      <div className=" border bg-card p-6">
        <h3 className="mb-4 font-semibold">{t('paymentMethod')}</h3>
        <div className="flex items-center justify-between border bg-secondary/30 p-4">
          <div className="flex items-center gap-3">
            <CreditCard size={24} className="text-muted-foreground" />
            <div>
              <p className="font-medium">{t('noPaymentMethod')}</p>
              <p className="text-sm text-muted-foreground">
                {t('addPaymentHint')}
              </p>
            </div>
          </div>
          <button
            onClick={handleAddPaymentMethod}
            disabled={loading}
            className={buttonVariants({ variant: 'secondary' })}
          >
            {t('addCard')}
          </button>
        </div>
      </div>

      {/* Billing history */}
      <div className=" border bg-card p-6">
        <h3 className="mb-4 font-semibold">{t('history')}</h3>
        <p className="text-sm text-muted-foreground">
          {t('noInvoices')}
        </p>
      </div>
    </div>
  );
}

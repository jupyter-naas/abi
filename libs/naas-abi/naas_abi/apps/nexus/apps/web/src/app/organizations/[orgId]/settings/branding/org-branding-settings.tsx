'use client';

import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
} from 'react';
import {
  Check,
  Image as ImageIcon,
  LogIn,
  Monitor,
  Moon,
  Palette,
  PanelBottom,
  Presentation,
  RectangleHorizontal,
  Square,
  Sun,
  SunMoon,
  Upload,
  Wallpaper,
} from 'lucide-react';
import type { ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { accentProblem } from '@/lib/accent-contrast';
import {
  accentsDraft,
  accentsPayload,
  fetchOrganizationSlidesTheme,
  type SlidesTheme,
} from '@/lib/slides-theme';
import { AccentTooLight } from '@/components/settings/color-choices';
import { useOrganizationStore, type Organization } from '@/stores/organization';
import { authFetch } from '@/stores/auth';
import { getApiUrl } from '@/lib/config';
import { Checkbox } from '@/components/ui/checkbox';
import { buttonVariants } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { Card } from '@/components/ui/card';
import '../components/org-settings-components.css';
import { DeckThemeFields, type DeckLogoKind, type DeckThemeDraft } from './deck-theme-fields';
import './branding.css';

// The fields of the other settings pages (Organization › General).
const inputClass = 'org-settings-input';
const labelClass = 'org-settings-field-label';
const hintClass = 'org-settings-field-hint';

/** A section titled as the other settings pages: a 16px icon and a sentence-case title. */
function Section({
  icon: Icon,
  title,
  description,
  children,
}: {
  icon: typeof Check;
  title: string;
  description?: ReactNode;
  children: ReactNode;
}) {
  return (
    <Card
      title={
        <span className="flex items-center gap-2">
          <Icon size={16} className="text-muted-foreground" />
          {title}
        </span>
      }
      description={description}
      bodyClassName="space-y-6 p-4"
    >
      {children}
    </Card>
  );
}

const LOGO_TYPES = 'image/png,image/jpeg,image/jpg,image/gif,image/webp,image/svg+xml';
const LOGO_MAX_BYTES = 5 * 1024 * 1024;

export type OrgBrandingSettingsHandle = {
  save: () => Promise<boolean>;
  isDirty: () => boolean;
};

type BrandingSnapshot = {
  primaryColor: string;
  accentColor: string;
  backgroundColor: string;
  logoUrl: string;
  logoRectangleUrl: string;
  logoEmoji: string;
  loginCardColor: string;
  loginTextColor: string;
  loginInputColor: string;
  loginBorderRadius: string;
  loginBgImageUrl: string;
  showTermsFooter: boolean;
  showPoweredBy: boolean;
  loginFooterText: string;
  fontFamily: string;
  fontUrl: string;
  loginCardMaxWidth: string;
  loginCardPadding: string;
  defaultTheme: string;
  /** The deck theme fields (#2203), as JSON: one value to compare. */
  deckTheme: string;
};

function deckDraftFromOrg(org: Organization): DeckThemeDraft {
  return {
    paletteInk: org.paletteInk || '',
    paletteBackground: org.paletteBackground || '',
    paletteAccents: accentsDraft(org.paletteAccents),
    headingFont: org.headingFont || '',
    bodyFont: org.bodyFont || '',
    logoLightUrl: org.logoLightUrl || '',
    logoDarkUrl: org.logoDarkUrl || '',
  };
}

function snapshotFromOrg(org: Organization): BrandingSnapshot {
  return {
    primaryColor: org.primaryColor || '#22c55e',
    accentColor: org.accentColor || '',
    backgroundColor: org.backgroundColor || '',
    logoUrl: org.logoUrl || '',
    logoRectangleUrl: org.logoRectangleUrl || '',
    logoEmoji: org.logoEmoji || '',
    loginCardColor: org.loginCardColor || '',
    loginTextColor: org.loginTextColor || '',
    loginInputColor: org.loginInputColor || '',
    loginBorderRadius: org.loginBorderRadius || '',
    loginBgImageUrl: org.loginBgImageUrl || '',
    showTermsFooter: org.showTermsFooter ?? true,
    showPoweredBy: org.showPoweredBy ?? true,
    loginFooterText: org.loginFooterText || '',
    fontFamily: org.fontFamily || '',
    fontUrl: org.fontUrl || '',
    loginCardMaxWidth: org.loginCardMaxWidth || '',
    loginCardPadding: org.loginCardPadding || '',
    defaultTheme: org.defaultTheme || '',
    deckTheme: JSON.stringify(deckDraftFromOrg(org)),
  };
}

function ColorInput({
  label,
  value,
  onChange,
  placeholder,
  hint,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  hint?: string;
}) {
  return (
    <div className="space-y-2">
      <label className={labelClass}>{label}</label>
      <div className="flex items-center gap-2">
        <input
          type="color"
          value={value || '#000000'}
          onChange={(e) => onChange(e.target.value)}
          className="h-10 w-10 shrink-0 cursor-pointer border border-input bg-background p-0.5"
        />
        <input
          type="text"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={placeholder || '#000000'}
          className={cn(inputClass, 'flex-1')}
        />
      </div>
      {hint && <p className={hintClass}>{hint}</p>}
    </div>
  );
}

type OrgBrandingSettingsProps = {
  orgId: string;
  orgDisplayName: string;
  onDirtyChange?: (dirty: boolean) => void;
};

export const OrgBrandingSettings = forwardRef<
  OrgBrandingSettingsHandle,
  OrgBrandingSettingsProps
>(function OrgBrandingSettings({ orgId, orgDisplayName, onDirtyChange }, ref) {
  const t = useTranslations('settings.organization.branding');
  const { organizations, fetchOrganizations, updateOrganization } = useOrganizationStore();
  const org = organizations.find((row) => row.id === orgId) ?? null;

  const [primaryColor, setPrimaryColor] = useState('#22c55e');
  const [accentColor, setAccentColor] = useState('');
  const [backgroundColor, setBackgroundColor] = useState('');
  const [logoUrl, setLogoUrl] = useState('');
  const [logoRectangleUrl, setLogoRectangleUrl] = useState('');
  const [logoEmoji, setLogoEmoji] = useState('');
  const [loginCardColor, setLoginCardColor] = useState('');
  const [loginTextColor, setLoginTextColor] = useState('');
  const [loginInputColor, setLoginInputColor] = useState('');
  const [loginBorderRadius, setLoginBorderRadius] = useState('');
  const [loginBgImageUrl, setLoginBgImageUrl] = useState('');
  const [showTermsFooter, setShowTermsFooter] = useState(true);
  const [showPoweredBy, setShowPoweredBy] = useState(true);
  const [loginFooterText, setLoginFooterText] = useState('');
  const [fontFamily, setFontFamily] = useState('');
  const [fontUrl, setFontUrl] = useState('');
  const [loginCardMaxWidth, setLoginCardMaxWidth] = useState('');
  const [loginCardPadding, setLoginCardPadding] = useState('');
  const [defaultTheme, setDefaultTheme] = useState('');
  const [deck, setDeck] = useState<DeckThemeDraft>(() => ({
    paletteInk: '',
    paletteBackground: '',
    paletteAccents: accentsDraft(null),
    headingFont: '',
    bodyFont: '',
    logoLightUrl: '',
    logoDarkUrl: '',
  }));
  const [derivedTheme, setDerivedTheme] = useState<SlidesTheme | null>(null);
  const [uploadingDeck, setUploadingDeck] = useState<DeckLogoKind | null>(null);
  const baselineRef = useRef<BrandingSnapshot | null>(null);

  const [uploadingSquare, setUploadingSquare] = useState(false);
  const [uploadingRect, setUploadingRect] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const fileSquareRef = useRef<HTMLInputElement>(null);
  const fileRectRef = useRef<HTMLInputElement>(null);
  const API_BASE = getApiUrl();

  useEffect(() => {
    void fetchOrganizations();
  }, [fetchOrganizations]);

  // What decks get for the fields left on Auto: the theme derived from the saved branding.
  const refreshDerivedTheme = useCallback(async () => {
    setDerivedTheme(await fetchOrganizationSlidesTheme(orgId));
  }, [orgId]);
  useEffect(() => {
    void refreshDerivedTheme();
  }, [refreshDerivedTheme]);

  const applySnapshot = useCallback((snapshot: BrandingSnapshot) => {
    setPrimaryColor(snapshot.primaryColor);
    setAccentColor(snapshot.accentColor);
    setBackgroundColor(snapshot.backgroundColor);
    setLogoUrl(snapshot.logoUrl);
    setLogoRectangleUrl(snapshot.logoRectangleUrl);
    setLogoEmoji(snapshot.logoEmoji);
    setLoginCardColor(snapshot.loginCardColor);
    setLoginTextColor(snapshot.loginTextColor);
    setLoginInputColor(snapshot.loginInputColor);
    setLoginBorderRadius(snapshot.loginBorderRadius);
    setLoginBgImageUrl(snapshot.loginBgImageUrl);
    setShowTermsFooter(snapshot.showTermsFooter);
    setShowPoweredBy(snapshot.showPoweredBy);
    setLoginFooterText(snapshot.loginFooterText);
    setFontFamily(snapshot.fontFamily);
    setFontUrl(snapshot.fontUrl);
    setLoginCardMaxWidth(snapshot.loginCardMaxWidth);
    setLoginCardPadding(snapshot.loginCardPadding);
    setDefaultTheme(snapshot.defaultTheme);
    setDeck(JSON.parse(snapshot.deckTheme) as DeckThemeDraft);
    baselineRef.current = snapshot;
  }, []);

  useEffect(() => {
    if (org) {
      applySnapshot(snapshotFromOrg(org));
    }
  }, [org, applySnapshot]);

  const currentSnapshot = (): BrandingSnapshot => ({
    primaryColor,
    accentColor,
    backgroundColor,
    logoUrl,
    logoRectangleUrl,
    logoEmoji,
    loginCardColor,
    loginTextColor,
    loginInputColor,
    loginBorderRadius,
    loginBgImageUrl,
    showTermsFooter,
    showPoweredBy,
    loginFooterText,
    fontFamily,
    fontUrl,
    loginCardMaxWidth,
    loginCardPadding,
    defaultTheme,
    deckTheme: JSON.stringify(deck),
  });

  const isDirty = useCallback(() => {
    const baseline = baselineRef.current;
    if (!baseline) return false;
    const current = currentSnapshot();
    return (Object.keys(baseline) as (keyof BrandingSnapshot)[]).some(
      (key) => baseline[key] !== current[key]
    );
  }, [
    primaryColor,
    accentColor,
    backgroundColor,
    logoUrl,
    logoRectangleUrl,
    logoEmoji,
    loginCardColor,
    loginTextColor,
    loginInputColor,
    loginBorderRadius,
    loginBgImageUrl,
    showTermsFooter,
    showPoweredBy,
    loginFooterText,
    fontFamily,
    fontUrl,
    loginCardMaxWidth,
    loginCardPadding,
    defaultTheme,
    deck,
  ]);

  useEffect(() => {
    onDirtyChange?.(isDirty());
  }, [isDirty, onDirtyChange]);

  const save = useCallback(async (): Promise<boolean> => {
    if (!org || !isDirty()) return true;
    const updated = await updateOrganization(org.id, {
      primaryColor: primaryColor || undefined,
      accentColor: accentColor || undefined,
      backgroundColor: backgroundColor || undefined,
      fontFamily: fontFamily || undefined,
      fontUrl: fontUrl || undefined,
      loginCardMaxWidth: loginCardMaxWidth || undefined,
      loginCardPadding: loginCardPadding || undefined,
      logoUrl: logoUrl || undefined,
      logoRectangleUrl: logoRectangleUrl || undefined,
      logoEmoji: logoEmoji || undefined,
      loginCardColor: loginCardColor || undefined,
      loginTextColor: loginTextColor || undefined,
      loginInputColor: loginInputColor || undefined,
      loginBorderRadius: loginBorderRadius !== '' ? loginBorderRadius : undefined,
      loginBgImageUrl: loginBgImageUrl || undefined,
      showTermsFooter,
      showPoweredBy,
      loginFooterText: loginFooterText || undefined,
      defaultTheme: defaultTheme || undefined,
      // Null clears a deck field: it is derived again.
      paletteInk: deck.paletteInk || null,
      paletteBackground: deck.paletteBackground || null,
      paletteAccents: accentsPayload(deck.paletteAccents),
      headingFont: deck.headingFont || null,
      bodyFont: deck.bodyFont || null,
      logoLightUrl: deck.logoLightUrl || null,
      logoDarkUrl: deck.logoDarkUrl || null,
    });
    if (updated) {
      applySnapshot(snapshotFromOrg(updated));
      void refreshDerivedTheme();
      window.dispatchEvent(new CustomEvent('org-branding-updated'));
      return true;
    }
    return false;
  }, [
    org,
    isDirty,
    updateOrganization,
    primaryColor,
    accentColor,
    backgroundColor,
    fontFamily,
    fontUrl,
    loginCardMaxWidth,
    loginCardPadding,
    logoUrl,
    logoRectangleUrl,
    logoEmoji,
    loginCardColor,
    loginTextColor,
    loginInputColor,
    loginBorderRadius,
    loginBgImageUrl,
    showTermsFooter,
    showPoweredBy,
    loginFooterText,
    defaultTheme,
    deck,
    applySnapshot,
    refreshDerivedTheme,
  ]);

  useImperativeHandle(ref, () => ({ save, isDirty }), [save, isDirty]);

  if (!org) {
    return <div className="org-settings-loading">{t('loadingBranding')}</div>;
  }

  const resolveApiUrl = (url: string) => (url.startsWith('/') ? `${API_BASE}${url}` : url);

  /** Upload a logo (square, wide, or a deck's light or dark one): the API stores it and answers its URL. */
  const uploadLogo = async (kind: 'square' | 'rectangle' | DeckLogoKind, input: HTMLInputElement) => {
    const file = input.files?.[0];
    if (!file) return;
    setUploadError(null);
    if (file.size > LOGO_MAX_BYTES) {
      setUploadError(t('upload.tooLarge'));
      input.value = '';
      return;
    }
    const setUploading = (on: boolean) => {
      if (kind === 'square') setUploadingSquare(on);
      else if (kind === 'rectangle') setUploadingRect(on);
      else setUploadingDeck(on ? kind : null);
    };
    setUploading(true);
    try {
      const fd = new FormData();
      fd.append('file', file);
      const res = await authFetch(`/api/organizations/${orgId}/upload-logo-${kind}`, {
        method: 'POST',
        body: fd,
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || t('upload.failed'));
      }
      const data = await res.json();
      if (kind === 'light' || kind === 'dark') {
        const url: string | undefined = data[`logo_${kind}_url`];
        if (url) setDeck((current) => ({ ...current, [kind === 'light' ? 'logoLightUrl' : 'logoDarkUrl']: resolveApiUrl(url) }));
        await fetchOrganizations();
        void refreshDerivedTheme();
        return;
      }
      const url: string | undefined = kind === 'square' ? data.logo_url : data.logo_rectangle_url;
      const full = url ? resolveApiUrl(url) : url;
      if (full) (kind === 'square' ? setLogoUrl : setLogoRectangleUrl)(full);
      await fetchOrganizations();
    } catch (err: unknown) {
      setUploadError(err instanceof Error ? err.message : t('upload.failed'));
    } finally {
      setUploading(false);
      input.value = '';
    }
  };

  return (
    <div className="org-settings-branding-form">
      {uploadError && <Notice tone="error">{uploadError}</Notice>}

      <div className="org-settings-branding-logos">
        <Section icon={Square} title={t('square.title')}>
          <div className="org-settings-branding-preview" data-logo-preview="square">
            {logoUrl ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={logoUrl} alt={t('square.title')} className="h-16 w-16 object-contain" />
            ) : (
              <div className="flex h-16 w-16 items-center justify-center bg-muted text-2xl" data-logo-fallback="">
                {logoEmoji || orgDisplayName.charAt(0) || '🏢'}
              </div>
            )}
          </div>
          <input
            ref={fileSquareRef}
            type="file"
            accept={LOGO_TYPES}
            onChange={(e) => void uploadLogo('square', e.currentTarget)}
            className="hidden"
          />
          <button
            type="button"
            onClick={() => fileSquareRef.current?.click()}
            disabled={uploadingSquare}
            className={buttonVariants({ variant: 'secondary', size: 'sm' })}
          >
            <Upload size={14} />
            {uploadingSquare ? t('upload.uploading') : t('square.upload')}
          </button>
          <div className="space-y-2">
            <label className={labelClass} htmlFor="org-logo-square">
              URL
            </label>
            <input
              id="org-logo-square"
              type="text"
              value={logoUrl}
              onChange={(e) => setLogoUrl(e.target.value)}
              placeholder={t('square.urlPlaceholder')}
              className={inputClass}
            />
            <p className={hintClass}>{t('square.hint')}</p>
          </div>
          <div className="space-y-2">
            <label className={labelClass} htmlFor="org-logo-emoji">
              {t('emoji.label')}
            </label>
            <input
              id="org-logo-emoji"
              type="text"
              value={logoEmoji}
              onChange={(e) => setLogoEmoji(e.target.value)}
              placeholder={t('emoji.placeholder')}
              className={inputClass}
            />
            <p className={hintClass}>{t('emoji.hint')}</p>
          </div>
        </Section>

        <Section icon={RectangleHorizontal} title={t('wide.title')}>
          <div className="org-settings-branding-preview" data-logo-preview="rectangle">
            {logoRectangleUrl ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={logoRectangleUrl} alt={t('wide.title')} className="h-16 max-w-full object-contain" />
            ) : (
              <p className={hintClass}>{t('wide.empty')}</p>
            )}
          </div>
          <input
            ref={fileRectRef}
            type="file"
            accept={LOGO_TYPES}
            onChange={(e) => void uploadLogo('rectangle', e.currentTarget)}
            className="hidden"
          />
          <button
            type="button"
            onClick={() => fileRectRef.current?.click()}
            disabled={uploadingRect}
            className={buttonVariants({ variant: 'secondary', size: 'sm' })}
          >
            <Upload size={14} />
            {uploadingRect ? t('upload.uploading') : t('wide.upload')}
          </button>
          <div className="space-y-2">
            <label className={labelClass} htmlFor="org-logo-rectangle">
              URL
            </label>
            <input
              id="org-logo-rectangle"
              type="text"
              value={logoRectangleUrl}
              onChange={(e) => setLogoRectangleUrl(e.target.value)}
              placeholder={t('wide.urlPlaceholder')}
              className={inputClass}
            />
            <p className={hintClass}>{t('wide.hint')}</p>
          </div>
        </Section>
      </div>

      <Section icon={Palette} title={t('colors.title')}>
        <div className="grid gap-6 sm:grid-cols-2">
          <ColorInput
            label={t('colors.primary')}
            value={primaryColor}
            onChange={setPrimaryColor}
            placeholder="#171C8F"
            hint={t('colors.primaryHint')}
          />
          <div className="space-y-2">
            <ColorInput
              label={t('colors.accent')}
              value={accentColor}
              onChange={setAccentColor}
              placeholder="#0072CE"
              hint={t('colors.accentHint')}
            />
            {(() => {
              const problem = accentProblem(accentColor);
              return problem ? (
                <AccentTooLight
                  color={accentColor}
                  ratio={problem.ratio}
                  suggestion={problem.suggestion}
                  onUse={setAccentColor}
                />
              ) : null;
            })()}
          </div>
        </div>
        <div className="grid gap-6 sm:grid-cols-2">
          <div className="space-y-2">
            <label className={labelClass}>{t('font.family')}</label>
            <input
              type="text"
              value={fontFamily}
              onChange={(e) => setFontFamily(e.target.value)}
              placeholder="halyard-text, Arial, sans-serif"
              className={inputClass}
            />
            <p className={hintClass}>{t('font.familyHint')}</p>
          </div>
          <div className="space-y-2">
            <label className={labelClass}>{t('font.url')}</label>
            <input
              type="text"
              value={fontUrl}
              onChange={(e) => setFontUrl(e.target.value)}
              placeholder={t('font.urlPlaceholder')}
              className={inputClass}
            />
            <p className={hintClass}>{t('font.urlHint')}</p>
          </div>
        </div>
      </Section>

      <Section icon={Presentation} title={t('deck.title')} description={t('deck.description')}>
        <DeckThemeFields
          draft={deck}
          derived={derivedTheme}
          uploading={uploadingDeck}
          resolveUrl={resolveApiUrl}
          onChange={(patch) => setDeck((current) => ({ ...current, ...patch }))}
          onUpload={(kind, input) => void uploadLogo(kind, input)}
        />
      </Section>

      <Section icon={Wallpaper} title={t('background.title')}>
        <div className="grid gap-6 sm:grid-cols-2">
          <ColorInput
            label={t('background.color')}
            value={backgroundColor}
            onChange={setBackgroundColor}
            placeholder="#f0f4f8"
            hint={t('background.colorHint')}
          />
          <div className="space-y-2">
            <label className={labelClass}>{t('background.image')}</label>
            <input
              type="text"
              value={loginBgImageUrl}
              onChange={(e) => setLoginBgImageUrl(e.target.value)}
              placeholder="https://..."
              className={inputClass}
            />
            <p className={hintClass}>{t('background.imageHint')}</p>
          </div>
        </div>
        {loginBgImageUrl && (
          <div className="org-settings-branding-preview">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={loginBgImageUrl} alt={t('background.alt')} className="h-24 w-full object-cover" />
          </div>
        )}
      </Section>

      <Section icon={LogIn} title={t('card.title')}>
        <div className="grid gap-6 sm:grid-cols-3">
          <ColorInput
            label={t('card.background')}
            value={loginCardColor}
            onChange={setLoginCardColor}
            placeholder="#FFFFFF"
            hint={t('card.backgroundHint')}
          />
          <ColorInput
            label={t('card.text')}
            value={loginTextColor}
            onChange={setLoginTextColor}
            placeholder="#25282A"
            hint={t('card.textHint')}
          />
          <ColorInput
            label={t('card.input')}
            value={loginInputColor}
            onChange={setLoginInputColor}
            placeholder="#F4F4F4"
            hint={t('card.inputHint')}
          />
        </div>
        <div className="grid gap-6 sm:grid-cols-2">
          <div className="space-y-2">
            <label className={labelClass}>{t('card.maxWidth')}</label>
            <input
              type="text"
              value={loginCardMaxWidth}
              onChange={(e) => setLoginCardMaxWidth(e.target.value)}
              placeholder="440px"
              className={inputClass}
            />
            <p className={hintClass}>{t('card.maxWidthHint')}</p>
          </div>
          <div className="space-y-2">
            <label className={labelClass}>{t('card.padding')}</label>
            <input
              type="text"
              value={loginCardPadding}
              onChange={(e) => setLoginCardPadding(e.target.value)}
              placeholder="2.5rem 3rem 3rem"
              className={inputClass}
            />
            <p className={hintClass}>{t('card.paddingHint')}</p>
          </div>
        </div>
        <div className="space-y-2">
          <label className={labelClass}>{t('card.radius')}</label>
          <div className="flex items-center gap-4">
            <input
              type="range"
              min="0"
              max="24"
              value={loginBorderRadius || '0'}
              onChange={(e) => setLoginBorderRadius(e.target.value)}
              className="flex-1"
            />
            <input
              type="text"
              value={loginBorderRadius}
              onChange={(e) => setLoginBorderRadius(e.target.value)}
              placeholder="0"
              className={cn(inputClass, 'w-20 text-center')}
            />
            <span className="text-sm text-muted-foreground">px</span>
          </div>
          <p className={hintClass}>{t('card.radiusHint')}</p>
        </div>
      </Section>

      <Section
        icon={SunMoon}
        title={t('theme.title')}
        description={t('theme.description')}
      >
        <div className="grid grid-cols-3 gap-3">
          {(
            [
              { id: 'light', icon: Sun },
              { id: 'dark', icon: Moon },
              { id: 'system', icon: Monitor },
            ] as const
          ).map((option) => {
            const Icon = option.icon;
            const isSelected = defaultTheme === (option.id === 'system' ? '' : option.id);

            return (
              <button
                key={option.id}
                type="button"
                onClick={async () => {
                  const themeValue = option.id === 'system' ? '' : option.id;
                  setDefaultTheme(themeValue);
                  await updateOrganization(org.id, {
                    defaultTheme: themeValue || undefined,
                  });
                  await fetchOrganizations();
                  window.dispatchEvent(new CustomEvent('org-branding-updated'));
                }}
                className={cn(
                  'relative flex flex-col items-start gap-3 border p-4 text-left transition-all',
                  'hover:border-primary/50 hover:bg-muted/50',
                  isSelected ? 'border-primary bg-primary/5' : 'border-border bg-card'
                )}
              >
                {isSelected && (
                  <div className="absolute right-3 top-3">
                    <Check size={16} className="text-primary" />
                  </div>
                )}
                <div
                  className={cn(
                    'flex h-10 w-10 items-center justify-center ',
                    isSelected ? 'bg-primary/10 text-primary' : 'bg-muted text-muted-foreground'
                  )}
                >
                  <Icon size={20} />
                </div>
                <div>
                  <p className="font-medium">{t(`theme.options.${option.id}.label`)}</p>
                  <p className="text-xs text-muted-foreground">{t(`theme.options.${option.id}.description`)}</p>
                </div>
              </button>
            );
          })}
        </div>
        <p className={hintClass}>{t('theme.hint')}</p>
      </Section>

      <Section icon={PanelBottom} title={t('footer.title')}>
        <div className="space-y-2">
          <label className={labelClass}>{t('footer.text')}</label>
          <input
            type="text"
            value={loginFooterText}
            onChange={(e) => setLoginFooterText(e.target.value)}
            placeholder={t('footer.textPlaceholder')}
            className={inputClass}
          />
          <p className={hintClass}>{t('footer.textHint')}</p>
        </div>
        <div className="space-y-4">
          <label className="flex cursor-pointer items-center gap-3">
            <Checkbox checked={showTermsFooter} onCheckedChange={setShowTermsFooter} />
            <div>
              <p className="text-sm font-medium">{t('footer.terms')}</p>
              <p className="text-xs text-muted-foreground">
                {t('footer.termsHint')}
              </p>
            </div>
          </label>
          <label className="flex cursor-pointer items-center gap-3">
            <Checkbox checked={showPoweredBy} onCheckedChange={setShowPoweredBy} />
            <div>
              <p className="text-sm font-medium">{t('footer.poweredBy')}</p>
              <p className="text-xs text-muted-foreground">{t('footer.poweredByHint')}</p>
            </div>
          </label>
        </div>
      </Section>
    </div>
  );
});

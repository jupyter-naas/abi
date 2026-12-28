'use client';

import { useRef } from 'react';
import { Upload } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { buttonVariants } from '@/components/ui/button';
import { OFFICE_FONTS, type SlidesTheme } from '@/lib/slides-theme';

/** The deck theme fields of the branding (#2203), as the form edits them: '' is derived. */
export type DeckThemeDraft = {
  paletteInk: string;
  paletteBackground: string;
  paletteAccents: string[];
  headingFont: string;
  bodyFont: string;
  logoLightUrl: string;
  logoDarkUrl: string;
};

export type DeckLogoKind = 'light' | 'dark';

const LOGO_TYPES = 'image/png,image/jpeg,image/jpg,image/gif,image/webp,image/svg+xml';

/** One colour of the palette: the chosen one, else the derived one marked Auto. */
function Swatch({
  name,
  value,
  derived,
  onChange,
}: {
  name: string;
  value: string;
  derived: string | undefined;
  onChange: (value: string) => void;
}) {
  const t = useTranslations('settings.organization.branding.deck');
  const shown = value || derived || '#ffffff';
  return (
    <div className="org-settings-deck-swatch" data-swatch={name} data-derived={value ? undefined : ''}>
      <label className="org-settings-deck-chip" style={{ backgroundColor: shown }} title={shown}>
        <input
          type="color"
          value={shown}
          onChange={(e) => onChange(e.target.value)}
          aria-label={name}
          className="sr-only"
        />
      </label>
      <span className="org-settings-deck-swatch-name">{name}</span>
      {value ? (
        <button type="button" className="org-settings-deck-swatch-state" onClick={() => onChange('')}>
          {t('reset')}
        </button>
      ) : (
        <span className="org-settings-deck-swatch-state">{t('auto')}</span>
      )}
    </div>
  );
}

function FontSelect({
  id,
  label,
  value,
  derived,
  onChange,
}: {
  id: string;
  label: string;
  value: string;
  derived: string | undefined;
  onChange: (value: string) => void;
}) {
  const t = useTranslations('settings.organization.branding.deck');
  return (
    <div className="space-y-2">
      <label className="org-settings-field-label" htmlFor={id}>
        {label}
      </label>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)} className="org-settings-input">
        <option value="">{t('fontAuto', { font: derived ?? 'Arial' })}</option>
        {OFFICE_FONTS.map((font) => (
          <option key={font} value={font}>
            {font}
          </option>
        ))}
      </select>
    </div>
  );
}

function LogoTile({
  kind,
  value,
  derived,
  uploading,
  resolve,
  onUpload,
  onRemove,
}: {
  kind: DeckLogoKind;
  value: string;
  derived: string | null | undefined;
  uploading: boolean;
  resolve: (url: string) => string;
  onUpload: (kind: DeckLogoKind, input: HTMLInputElement) => void;
  onRemove: () => void;
}) {
  const t = useTranslations('settings.organization.branding.deck');
  const fileRef = useRef<HTMLInputElement>(null);
  const shown = value || derived || '';
  const title = kind === 'light' ? t('logoLight') : t('logoDark');
  return (
    <div className="space-y-2">
      <span className="org-settings-field-label">{title}</span>
      <div className="org-settings-deck-logo" data-logo-preview={kind}>
        {shown ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={resolve(shown)} alt={title} className="h-12 max-w-full object-contain" />
        ) : (
          <span className="org-settings-deck-logo-empty">{t('logoNone')}</span>
        )}
      </div>
      <input
        ref={fileRef}
        type="file"
        accept={LOGO_TYPES}
        onChange={(e) => onUpload(kind, e.currentTarget)}
        className="hidden"
      />
      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={() => fileRef.current?.click()}
          disabled={uploading}
          className={buttonVariants({ variant: 'secondary', size: 'sm' })}
        >
          <Upload size={14} />
          {uploading ? t('uploading') : t('upload')}
        </button>
        {value && (
          <button type="button" onClick={onRemove} className={buttonVariants({ variant: 'ghost', size: 'sm' })}>
            {t('remove')}
          </button>
        )}
      </div>
      {!value && (
        <p className="org-settings-field-hint">{kind === 'light' ? t('logoLightHint') : t('logoDarkHint')}</p>
      )}
    </div>
  );
}

/**
 * Branding › Presentations: the deck theme. Every field shows what decks use; one left on Auto
 * follows the brand (the derived theme, `GET /api/organizations/{id}/slides-theme`).
 */
export function DeckThemeFields({
  draft,
  derived,
  uploading,
  resolveUrl,
  onChange,
  onUpload,
}: {
  draft: DeckThemeDraft;
  derived: SlidesTheme | null;
  uploading: DeckLogoKind | null;
  resolveUrl: (url: string) => string;
  onChange: (patch: Partial<DeckThemeDraft>) => void;
  onUpload: (kind: DeckLogoKind, input: HTMLInputElement) => void;
}) {
  const t = useTranslations('settings.organization.branding.deck');
  const palette = derived?.palette;
  const setAccent = (index: number, value: string) =>
    onChange({ paletteAccents: draft.paletteAccents.map((c, i) => (i === index ? value : c)) });

  return (
    <>
      <div className="space-y-2">
        <span className="org-settings-field-label">{t('palette')}</span>
        <div className="org-settings-deck-palette">
          <Swatch
            name={t('ink')}
            value={draft.paletteInk}
            derived={palette?.ink}
            onChange={(paletteInk) => onChange({ paletteInk })}
          />
          <Swatch
            name={t('background')}
            value={draft.paletteBackground}
            derived={palette?.background}
            onChange={(paletteBackground) => onChange({ paletteBackground })}
          />
          {draft.paletteAccents.map((value, index) => (
            <Swatch
              key={index}
              name={t('accent', { n: index + 1 })}
              value={value}
              derived={palette?.accents[index]}
              onChange={(color) => setAccent(index, color)}
            />
          ))}
        </div>
        <p className="org-settings-field-hint">{t('paletteHint')}</p>
      </div>
      <div className="grid gap-6 sm:grid-cols-2">
        <FontSelect
          id="org-deck-heading-font"
          label={t('headingFont')}
          value={draft.headingFont}
          derived={derived?.fonts.heading}
          onChange={(headingFont) => onChange({ headingFont })}
        />
        <FontSelect
          id="org-deck-body-font"
          label={t('bodyFont')}
          value={draft.bodyFont}
          derived={derived?.fonts.body}
          onChange={(bodyFont) => onChange({ bodyFont })}
        />
      </div>
      <p className="org-settings-field-hint">{t('fontHint')}</p>
      <div className="grid gap-6 sm:grid-cols-2">
        <LogoTile
          kind="light"
          value={draft.logoLightUrl}
          derived={derived?.logos.light}
          uploading={uploading === 'light'}
          resolve={resolveUrl}
          onUpload={onUpload}
          onRemove={() => onChange({ logoLightUrl: '' })}
        />
        <LogoTile
          kind="dark"
          value={draft.logoDarkUrl}
          derived={derived?.logos.dark}
          uploading={uploading === 'dark'}
          resolve={resolveUrl}
          onUpload={onUpload}
          onRemove={() => onChange({ logoDarkUrl: '' })}
        />
      </div>
    </>
  );
}

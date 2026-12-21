/**
 * Organization Settings › General: the organization's identity, the pure part (what
 * the form edits, and the `PATCH /api/organizations/<id>` body of what changed).
 */
import { useMemo } from 'react';
import { useTranslations } from 'next-intl';
import { msg, type Text } from '@/i18n/message';

export const IDENTITY_FIELDS = [
  'name',
  'legal_name',
  'registration_number',
  'vat_number',
  'website',
  'contact_email',
  'address_line1',
  'address_line2',
  'postal_code',
  'city',
  'country',
] as const;

export type IdentityField = (typeof IDENTITY_FIELDS)[number];
export type OrganizationIdentity = Record<IdentityField, string>;

/** One input of the identity form: Organization Settings › General and Platform › New organization. */
export type IdentityFieldSpec = {
  field: IdentityField;
  label: string;
  placeholder?: string;
  hint?: string;
  type?: 'text' | 'url' | 'email';
  autoComplete?: string;
};

/** The fields with a placeholder (`settings.organization.general.identity.placeholders`). */
type PlaceholderField = Exclude<IdentityField, 'postal_code' | 'city' | 'country'>;

type IdentityFieldDef = Omit<IdentityFieldSpec, 'label' | 'placeholder' | 'hint'> & {
  placeholder?: PlaceholderField;
  hint?: 'name';
};

const ORGANIZATION_DEFS: IdentityFieldDef[] = [
  { field: 'name', placeholder: 'name', hint: 'name' },
  { field: 'legal_name', placeholder: 'legal_name', autoComplete: 'organization' },
  { field: 'registration_number', placeholder: 'registration_number' },
  { field: 'vat_number', placeholder: 'vat_number' },
];

const CONTACT_DEFS: IdentityFieldDef[] = [
  { field: 'website', placeholder: 'website', type: 'url', autoComplete: 'url' },
  { field: 'contact_email', placeholder: 'contact_email', type: 'email', autoComplete: 'email' },
];

const ADDRESS_DEFS: IdentityFieldDef[] = [
  { field: 'address_line1', placeholder: 'address_line1', autoComplete: 'address-line1' },
  { field: 'address_line2', placeholder: 'address_line2', autoComplete: 'address-line2' },
  { field: 'postal_code', autoComplete: 'postal-code' },
  { field: 'city', autoComplete: 'address-level2' },
  { field: 'country', autoComplete: 'country-name' },
];

export type IdentityFieldGroups = {
  organization: IdentityFieldSpec[];
  contact: IdentityFieldSpec[];
  address: IdentityFieldSpec[];
};

/** The identity form's inputs, in the page's language, in three groups (memoized). */
export function useIdentityFields(): IdentityFieldGroups {
  const t = useTranslations('settings.organization.general.identity');
  return useMemo(() => {
    const spec = ({ placeholder, hint, ...def }: IdentityFieldDef): IdentityFieldSpec => ({
      ...def,
      label: t(`fields.${def.field}`),
      ...(placeholder ? { placeholder: t(`placeholders.${placeholder}`) } : {}),
      ...(hint ? { hint: t(`hints.${hint}`) } : {}),
    });
    return {
      organization: ORGANIZATION_DEFS.map(spec),
      contact: CONTACT_DEFS.map(spec),
      address: ADDRESS_DEFS.map(spec),
    };
  }, [t]);
}

/** The form's values from `GET /api/organizations/<id>`: a missing field is blank. */
export function identityFrom(data: Partial<Record<IdentityField, unknown>>): OrganizationIdentity {
  const identity = {} as OrganizationIdentity;
  for (const field of IDENTITY_FIELDS) {
    const value = data[field];
    identity[field] = typeof value === 'string' ? value : '';
  }
  return identity;
}

/**
 * What changed, as the PATCH body: trimmed, a cleared field sent as null (the API
 * clears it). The name cannot be cleared, so a blank name is left out.
 */
export function identityChanges(
  initial: OrganizationIdentity,
  current: OrganizationIdentity
): Partial<Record<IdentityField, string | null>> {
  const changes: Partial<Record<IdentityField, string | null>> = {};
  for (const field of IDENTITY_FIELDS) {
    const before = initial[field].trim();
    const after = current[field].trim();
    if (before === after) continue;
    if (field === 'name' && !after) continue;
    changes[field] = after || null;
  }
  return changes;
}

/** A website as typed ("acme.com") made a URL the API accepts ("https://acme.com"). */
export function normalizeWebsite(value: string): string {
  const trimmed = value.trim();
  if (!trimmed || /^[a-z][a-z0-9+.-]*:\/\//i.test(trimmed)) return trimmed;
  return `https://${trimmed}`;
}

/** The API's refusal of a save, in words for the page (its own `detail` as it says it, D6). */
export function identitySaveError(status: number, detail: unknown): Text {
  if (status === 403) return msg('settings.organization.general.saveError.forbidden');
  if (status === 422 && Array.isArray(detail)) {
    const fields = detail
      .map((issue) => (Array.isArray(issue?.loc) ? issue.loc[issue.loc.length - 1] : null))
      .filter((field): field is string => typeof field === 'string');
    if (fields.includes('website')) return msg('settings.organization.general.saveError.website');
    if (fields.includes('contact_email')) return msg('settings.organization.general.saveError.contactEmail');
    if (fields.includes('timezone')) return msg('settings.organization.general.saveError.timezone');
    if (fields.length) {
      return msg('settings.organization.general.saveError.check', { fields: fields.join(', ').replace(/_/g, ' ') });
    }
  }
  if (typeof detail === 'string' && detail) return detail;
  return msg('settings.organization.general.saveError.generic');
}

/**
 * A new organization's identity, as the create body takes it: trimmed, blanks left
 * out, the website made a URL. The name is the caller's (`POST` needs it apart).
 */
export function identityCreateFields(
  values: OrganizationIdentity
): Partial<Record<Exclude<IdentityField, 'name'>, string>> {
  const body: Partial<Record<Exclude<IdentityField, 'name'>, string>> = {};
  for (const field of IDENTITY_FIELDS) {
    if (field === 'name') continue;
    const value = field === 'website' ? normalizeWebsite(values[field]) : values[field].trim();
    if (value) body[field] = value;
  }
  return body;
}

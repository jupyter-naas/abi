/**
 * Organization store for NEXUS.
 * Manages organization branding (public, pre-auth) and org membership (authed).
 */

import { readRoleChips, type RoleChip } from '@/components/people/role-chips';
import { create } from 'zustand';
import { getApiUrl } from '@/lib/config';
import { invalidateOrgBranding } from '@/lib/org-branding';
import { authFetch } from './auth';
import { msg, UserError } from '@/i18n/message';
import { classifyInviteAnswer, type InviteAnswer } from '@/lib/invitations';
import {
  memberStatus,
  organizationCreateBody,
  readCreatedPerson,
  readLevel,
  type Level,
  type MemberStatus,
  type WorkspaceAccess,
} from '@/lib/people';

const getApiBase = () => getApiUrl();
const normalize = (url?: string | null) =>
  (url && url.startsWith('/') ? `${getApiBase()}${url}` : url || undefined);

export interface OrganizationBranding {
  id: string;
  name: string;
  slug: string;
  logoUrl?: string;              // Square logo (icon, sidebar, compact)
  logoRectangleUrl?: string;      // Wide/horizontal logo (login page, headers)
  logoEmoji?: string;
  primaryColor: string;
  accentColor?: string;
  backgroundColor?: string;
  fontFamily?: string;
  fontUrl?: string;               // CSS/Typekit URL to load custom font
  loginCardMaxWidth?: string;     // e.g. "440px"
  loginCardPadding?: string;      // e.g. "2.5rem 3rem 3rem"
  loginCardColor?: string;        // Card background (e.g. #ffffff)
  loginTextColor?: string;        // Text color on card (e.g. #1a1a1a)
  loginInputColor?: string;       // Input background color (e.g. #F4F4F4)
  loginBorderRadius?: string;     // Border radius in px (e.g. "0" for sharp)
  loginBgImageUrl?: string;       // Background image URL
  showTermsFooter: boolean;
  showPoweredBy: boolean;
  loginFooterText?: string;       // Custom footer line (e.g. "© 2026 Forvis Mazars - Confidentiel")
  secondaryLogoUrl?: string;       // Second logo for dual-logo layout
  showLogoSeparator: boolean;      // Vertical bar between primary and secondary logo
  defaultTheme?: string;           // "light", "dark", or undefined (system)
}

export interface Organization {
  id: string;
  name: string;
  slug: string;
  ownerId: string;
  /** The caller's role there (IAM's), as `GET /api/organizations` lists it; null for none. */
  currentUserRole?: string | null;
  logoUrl?: string;
  logoRectangleUrl?: string;
  logoEmoji?: string;
  primaryColor?: string;
  accentColor?: string;
  backgroundColor?: string;
  fontFamily?: string;
  fontUrl?: string;
  loginCardMaxWidth?: string;
  loginCardPadding?: string;
  loginCardColor?: string;
  loginTextColor?: string;
  loginInputColor?: string;
  loginBorderRadius?: string;
  loginBgImageUrl?: string;
  showTermsFooter?: boolean;
  showPoweredBy?: boolean;
  loginFooterText?: string;
  secondaryLogoUrl?: string;
  showLogoSeparator?: boolean;
  defaultTheme?: string;
  /** The deck theme (Slides, #2203): unset is derived from the branding above. */
  paletteInk?: string | null;
  paletteBackground?: string | null;
  /** Six entries, each a colour or null (derived); null for all derived. */
  paletteAccents?: (string | null)[] | null;
  headingFont?: string | null;
  bodyFont?: string | null;
  logoLightUrl?: string | null;
  logoDarkUrl?: string | null;
  /** IANA name the organization's analytics periods follow (`UTC` by default). */
  timezone?: string;
  createdAt?: string;
  updatedAt?: string;
}

/** The deck theme fields of an organization as the API answers them. */
function deckThemeFields(org: Record<string, any>): Partial<Organization> {
  return {
    paletteInk: org.palette_ink ?? null,
    paletteBackground: org.palette_background ?? null,
    paletteAccents: Array.isArray(org.palette_accents) ? org.palette_accents : null,
    headingFont: org.heading_font ?? null,
    bodyFont: org.body_font ?? null,
    logoLightUrl: normalize(org.logo_light_url) || null,
    logoDarkUrl: normalize(org.logo_dark_url) || null,
  };
}

export interface OrganizationMember {
  id: string;
  organizationId: string;
  userId: string;
  /**
   * "admin" for an org admin, else their level at the organization ("member", "viewer"); null:
   * linked through some of its workspaces only (`source: "workspace"`).
   */
  role: 'admin' | 'member' | 'viewer' | null;
  /** An admin of the organization ("<O> admins"): reaches every workspace of it. */
  orgAdmin: boolean;
  /** Their level, in all their workspaces; null for a role of before held directly. */
  level: Level | null;
  /** Where they are linked to the organization from: the organization itself, or a workspace only. */
  source: 'organization' | 'workspace';
  /** Invited: created, has not signed in yet. */
  status: MemberStatus;
  /** Their IAM id: their Role is read by it. */
  principalId?: string | null;
  email?: string;
  name?: string;
  createdAt?: string;
  avatar?: string;
  organization?: string;
  jobTitle?: string;
  bio?: string;
  serviceLine?: string;
  country?: string;
  interest?: string;
  /** Their Role at the organization (groups, then policies attached to them). */
  roles: RoleChip[];
}

/** Sent with Create user: the account name (new accounts only) and the member profile. */
export type OrganizationMemberCreateProfile = {
  name?: string;
  organization?: string;
  job_title?: string;
  bio?: string;
  service_line?: string;
  country?: string;
  interest?: string;
};

/** No name: a member's full name is always their account name (users.name). */
export type OrganizationMemberProfileUpdate = {
  organization?: string;
  job_title?: string;
  bio?: string;
  service_line?: string;
  country?: string;
  interest?: string;
};

function mapMember(m: any): OrganizationMember {
  return {
    id: m.id,
    organizationId: m.organization_id,
    userId: m.user_id,
    // An owner of before administers the organization: Owner is no longer assigned.
    role: m.role === 'owner' || m.role === 'admin' ? 'admin' : m.role === 'member' || m.role === 'viewer' ? m.role : null,
    orgAdmin: m.org_admin === true || m.role === 'admin' || m.role === 'owner',
    level: readLevel(m.level),
    // An older row has no source: it holds an org role.
    source: m.source === 'workspace' ? 'workspace' : 'organization',
    status: memberStatus(m.status),
    principalId: typeof m.principal_id === 'string' && m.principal_id ? m.principal_id : null,
    roles: readRoleChips(m.roles),
    email: m.email,
    name: m.name,
    createdAt: m.created_at,
    avatar: m.avatar,
    organization: m.organization,
    jobTitle: m.job_title,
    bio: m.bio,
    serviceLine: m.service_line,
    country: m.country,
    interest: m.interest,
  };
}

/** The profile fields of a create request (the name goes on its own). */
function profileFields(profile: OrganizationMemberCreateProfile | undefined) {
  if (!profile) return undefined;
  const { name: _name, ...rest } = profile;
  void _name;
  return rest;
}

function cacheMember(
  set: (fn: (state: OrganizationState) => Partial<OrganizationState>) => void,
  orgId: string,
  userId: string,
  member: OrganizationMember
) {
  set((state) => {
    const currentMembers = state.membersCache[orgId] || [];
    return {
      membersCache: {
        ...state.membersCache,
        [orgId]: currentMembers.map((row) =>
          row.userId === userId ? member : row
        ),
      },
    };
  });
}

interface OrganizationState {
  // Branding (public, cached by slug)
  brandingCache: Record<string, OrganizationBranding>;
  brandingLoading: boolean;
  brandingError: string | null;

  // User's organizations (authed)
  organizations: Organization[];
  currentOrgSlug: string | null;

  // Organization members
  membersCache: Record<string, OrganizationMember[]>;
  membersLoading: boolean;

  // Actions
  fetchBranding: (slug: string) => Promise<OrganizationBranding | null>;
  getBranding: (slug: string) => OrganizationBranding | null;
  fetchOrganizations: () => Promise<void>;
  updateOrganization: (orgId: string, updates: Partial<Organization>) => Promise<Organization | null>;
  setCurrentOrgSlug: (slug: string | null) => void;
  
  // Member actions
  /** `roles: false`: without each one's Role (Users reads it a page at a time). */
  fetchMembers: (orgId: string, options?: { roles?: boolean }) => Promise<OrganizationMember[]>;
  // Adds the person as a member, or invites them when they have no account yet
  // (null: invited, see inviteToOrganization for what to tell the admin).
  inviteMember: (
    orgId: string,
    email: string,
    orgAdmin: boolean,
    profile?: OrganizationMemberCreateProfile
  ) => Promise<OrganizationMember | null>;
  inviteToOrganization: (
    orgId: string,
    invite: OrganizationInvite,
  ) => Promise<{ member: OrganizationMember | null; answer: InviteAnswer }>;
  updateMemberProfile: (
    orgId: string,
    userId: string,
    updates: OrganizationMemberProfileUpdate
  ) => Promise<OrganizationMember | null>;
  uploadMemberAvatar: (
    orgId: string,
    userId: string,
    file: File
  ) => Promise<OrganizationMember | null>;
  removeMemberAvatar: (orgId: string, userId: string) => Promise<OrganizationMember | null>;
  removeMember: (orgId: string, userId: string) => Promise<boolean>;
  /**
   * Remove someone from the organization in one step: every workspace of it and any org role
   * (their account stays). Returns the workspaces they left.
   */
  removeFromOrganization: (orgId: string, userId: string) => Promise<string[]>;
}

export interface OrganizationInvite {
  email: string;
  /** Their level, in all their workspaces; none keeps an existing person's. */
  level?: Level | null;
  /** An admin of the organization. */
  orgAdmin?: boolean;
  // The identity provider to invite through (only named when there is a choice).
  provider?: string;
  // Workspaces of the organization they join, each with "admin"; none (and no org admin): they
  // are one of the organization's people.
  workspaces?: WorkspaceAccess[];
  // Capability groups they are put in (`grp_…`).
  capabilities?: string[];
  // The member's organization profile, set when the person is created.
  profile?: OrganizationMemberCreateProfile;
}

export const useOrganizationStore = create<OrganizationState>()((set, get) => ({
  brandingCache: {},
  brandingLoading: false,
  brandingError: null,
  organizations: [],
  currentOrgSlug: null,
  membersCache: {},
  membersLoading: false,

  fetchBranding: async (slug: string): Promise<OrganizationBranding | null> => {
    // Return from cache if available
    const cached = get().brandingCache[slug];
    if (cached) return cached;

    set({ brandingLoading: true, brandingError: null });

    try {
      // Public endpoint - no auth needed
      const response = await fetch(`${getApiBase()}/api/organizations/slug/${slug}/branding`);

      if (!response.ok) {
        if (response.status === 404) {
          set({ brandingLoading: false, brandingError: 'Organization not found' });
          return null;
        }
        throw new Error('Failed to fetch branding');
      }

      const data = await response.json();

      const branding: OrganizationBranding = {
        id: data.id,
        name: data.name,
        slug: data.slug,
        logoUrl: normalize(data.logo_url),
        logoRectangleUrl: normalize(data.logo_rectangle_url),
        logoEmoji: data.logo_emoji,
        primaryColor: data.primary_color || '#34D399',
        accentColor: data.accent_color,
        backgroundColor: data.background_color,
        fontFamily: data.font_family,
        fontUrl: data.font_url || undefined,
        loginCardMaxWidth: data.login_card_max_width || undefined,
        loginCardPadding: data.login_card_padding || undefined,
        loginCardColor: data.login_card_color,
        loginTextColor: data.login_text_color,
        loginInputColor: data.login_input_color,
        loginBorderRadius: data.login_border_radius,
        loginBgImageUrl: normalize(data.login_bg_image_url),
        showTermsFooter: data.show_terms_footer ?? true,
        showPoweredBy: data.show_powered_by ?? true,
        loginFooterText: data.login_footer_text || undefined,
        secondaryLogoUrl: normalize(data.secondary_logo_url) || undefined,
        showLogoSeparator: data.show_logo_separator ?? false,
        defaultTheme: data.default_theme || undefined,
      };

      set((state) => ({
        brandingCache: { ...state.brandingCache, [slug]: branding },
        brandingLoading: false,
        brandingError: null,
      }));

      return branding;
    } catch (error) {
      set({
        brandingLoading: false,
        brandingError: error instanceof Error ? error.message : 'Failed to fetch branding',
      });
      return null;
    }
  },

  getBranding: (slug: string): OrganizationBranding | null => {
    return get().brandingCache[slug] || null;
  },

  fetchOrganizations: async (): Promise<void> => {
    try {
      const response = await authFetch('/api/organizations');
      if (!response.ok) {
        console.error('Failed to fetch organizations:', response.status);
        return;
      }
      const data = await response.json();

      const organizations: Organization[] = data.map((org: any) => ({
        id: org.id,
        name: org.name,
        slug: org.slug,
        ownerId: org.owner_id,
        logoUrl: normalize(org.logo_url),
        logoRectangleUrl: normalize(org.logo_rectangle_url),
        logoEmoji: org.logo_emoji,
        primaryColor: org.primary_color,
        accentColor: org.accent_color,
        backgroundColor: org.background_color,
        fontFamily: org.font_family,
        fontUrl: org.font_url || undefined,
        loginCardMaxWidth: org.login_card_max_width || undefined,
        loginCardPadding: org.login_card_padding || undefined,
        loginCardColor: org.login_card_color,
        loginTextColor: org.login_text_color,
        loginInputColor: org.login_input_color,
        loginBorderRadius: org.login_border_radius,
        loginBgImageUrl: normalize(org.login_bg_image_url),
        showTermsFooter: org.show_terms_footer ?? true,
        showPoweredBy: org.show_powered_by ?? true,
        loginFooterText: org.login_footer_text || undefined,
        secondaryLogoUrl: normalize(org.secondary_logo_url) || undefined,
        showLogoSeparator: org.show_logo_separator ?? false,
        defaultTheme: org.default_theme || undefined,
        ...deckThemeFields(org),
        timezone: org.timezone || 'UTC',
        createdAt: org.created_at,
        updatedAt: org.updated_at,
        currentUserRole: org.current_user_role ?? null,
      }));

      set({ organizations });
    } catch (error) {
      console.error('Failed to fetch organizations:', error);
    }
  },

  updateOrganization: async (orgId: string, updates: Partial<Organization>): Promise<Organization | null> => {
    try {
      // Convert camelCase to snake_case for API
      const apiUpdates: Record<string, any> = {};
      const keyMap: Record<string, string> = {
        name: 'name', slug: 'slug', logoUrl: 'logo_url', logoRectangleUrl: 'logo_rectangle_url',
        logoEmoji: 'logo_emoji', primaryColor: 'primary_color', accentColor: 'accent_color',
        backgroundColor: 'background_color', fontFamily: 'font_family',
        fontUrl: 'font_url', loginCardMaxWidth: 'login_card_max_width',
        loginCardPadding: 'login_card_padding', loginCardColor: 'login_card_color', loginTextColor: 'login_text_color',
        loginInputColor: 'login_input_color', loginBorderRadius: 'login_border_radius',
        loginBgImageUrl: 'login_bg_image_url', showTermsFooter: 'show_terms_footer',
        showPoweredBy: 'show_powered_by', loginFooterText: 'login_footer_text',
        secondaryLogoUrl: 'secondary_logo_url', showLogoSeparator: 'show_logo_separator',
        defaultTheme: 'default_theme', timezone: 'timezone',
        paletteInk: 'palette_ink', paletteBackground: 'palette_background',
        paletteAccents: 'palette_accents', headingFont: 'heading_font', bodyFont: 'body_font',
        logoLightUrl: 'logo_light_url', logoDarkUrl: 'logo_dark_url',
      };
      for (const [key, value] of Object.entries(updates)) {
        const apiKey = keyMap[key];
        if (apiKey) apiUpdates[apiKey] = value;
      }

      const response = await authFetch(`/api/organizations/${orgId}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(apiUpdates),
      });
      if (!response.ok) {
        console.error('Failed to update organization:', response.status);
        return null;
      }
      const org = await response.json();
      const updated: Organization = {
        id: org.id, name: org.name, slug: org.slug, ownerId: org.owner_id,
        logoUrl: normalize(org.logo_url), logoRectangleUrl: normalize(org.logo_rectangle_url),
        logoEmoji: org.logo_emoji, primaryColor: org.primary_color,
        accentColor: org.accent_color, backgroundColor: org.background_color,
        fontFamily: org.font_family, fontUrl: org.font_url || undefined,
        loginCardMaxWidth: org.login_card_max_width || undefined,
        loginCardPadding: org.login_card_padding || undefined,
        loginCardColor: org.login_card_color,
        loginTextColor: org.login_text_color, loginInputColor: org.login_input_color,
        loginBorderRadius: org.login_border_radius, loginBgImageUrl: org.login_bg_image_url,
        showTermsFooter: org.show_terms_footer ?? true, showPoweredBy: org.show_powered_by ?? true,
        loginFooterText: org.login_footer_text || undefined,
        secondaryLogoUrl: normalize(org.secondary_logo_url) || undefined,
        showLogoSeparator: org.show_logo_separator ?? false,
        defaultTheme: org.default_theme || undefined,
        ...deckThemeFields(org),
        timezone: org.timezone || 'UTC',
        createdAt: org.created_at, updatedAt: org.updated_at,
      };

      invalidateOrgBranding(orgId);
      // Update in local state
      set((state) => ({
        organizations: state.organizations.map((o) => o.id === orgId ? updated : o),
        // Invalidate branding cache for this org's slug
        brandingCache: Object.fromEntries(
          Object.entries(state.brandingCache).filter(([key]) => key !== updated.slug)
        ),
      }));

      return updated;
    } catch (error) {
      console.error('Failed to update organization:', error);
      return null;
    }
  },

  setCurrentOrgSlug: (slug: string | null) => {
    set({ currentOrgSlug: slug });
  },

  fetchMembers: async (orgId: string, { roles = true }: { roles?: boolean } = {}): Promise<OrganizationMember[]> => {
    set({ membersLoading: true });

    try {
      const response = await authFetch(`/api/organizations/${orgId}/members${roles ? '' : '?roles=false'}`);
      if (!response.ok) {
        console.error('Failed to fetch members:', response.status);
        set({ membersLoading: false });
        return [];
      }
      const data = await response.json();

      const members: OrganizationMember[] = data.map(mapMember);

      set((state) => ({
        membersCache: { ...state.membersCache, [orgId]: members },
        membersLoading: false,
      }));

      return members;
    } catch (error) {
      console.error('Failed to fetch members:', error);
      set({ membersLoading: false });
      return [];
    }
  },

  inviteMember: async (
    orgId: string,
    email: string,
    orgAdmin: boolean,
    profile: OrganizationMemberCreateProfile = {}
  ): Promise<OrganizationMember | null> => {
    const { member } = await get().inviteToOrganization(orgId, { email, orgAdmin, profile });
    return member;
  },

  inviteToOrganization: async (orgId: string, invite: OrganizationInvite) => {
    try {
      const response = await authFetch(`/api/organizations/${orgId}/members/invite`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        // One request with every workspace (POST /api/organizations/{org}/members/invite).
        body: JSON.stringify(
          organizationCreateBody({
            email: invite.email,
            name: invite.profile?.name,
            level: invite.level,
            orgAdmin: invite.orgAdmin,
            workspaces: invite.workspaces ?? [],
            capabilities: invite.capabilities,
            provider: invite.provider,
            profile: profileFields(invite.profile),
          })
        ),
      });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        const detail = data?.detail;
        // What the API says is shown as received (D6); with nothing said, a message of the catalog.
        if (typeof detail === 'string') throw new Error(detail);
        if (Array.isArray(detail)) {
          throw new Error(detail.map((d: { msg?: string }) => d.msg || String(d)).join(', '));
        }
        throw new UserError(msg('settings.organization.users.inviteFailed'));
      }
      const data = await response.json();

      // An older answer: someone with no account yet is invited, not added.
      const answer = classifyInviteAnswer(data);
      if (answer.kind === 'invited') {
        return { member: null, answer };
      }

      // The created-or-linked answer: the org member, or none (workspace access only).
      const created = readCreatedPerson(data);
      const raw = created ? created.member : data;
      if (!raw) return { member: null, answer };
      const member = mapMember(raw);

      // Update cache. Inviting an existing member resends their sign-in email
      // and returns that same membership, so replace rather than append.
      set((state) => {
        const currentMembers = state.membersCache[orgId] || [];
        const existingIndex = currentMembers.findIndex(
          (m) => m.userId === member.userId,
        );
        const nextMembers =
          existingIndex >= 0
            ? currentMembers.map((m, i) => (i === existingIndex ? member : m))
            : [...currentMembers, member];
        return {
          membersCache: {
            ...state.membersCache,
            [orgId]: nextMembers,
          },
        };
      });

      return { member, answer };
    } catch (error) {
      console.error('Failed to invite member:', error);
      throw error;
    }
  },

  updateMemberProfile: async (
    orgId: string,
    userId: string,
    updates: OrganizationMemberProfileUpdate
  ): Promise<OrganizationMember | null> => {
    try {
      const response = await authFetch(`/api/organizations/${orgId}/members/${userId}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(updates),
      });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail || 'Failed to update member');
      }
      const member = mapMember(await response.json());
      cacheMember(set, orgId, userId, member);
      return member;
    } catch (error) {
      console.error('Failed to update member profile:', error);
      throw error;
    }
  },

  uploadMemberAvatar: async (
    orgId: string,
    userId: string,
    file: File
  ): Promise<OrganizationMember | null> => {
    const form = new FormData();
    form.append('file', file);
    const response = await authFetch(
      `/api/organizations/${orgId}/members/${userId}/avatar`,
      { method: 'POST', body: form }
    );
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.detail || 'Failed to upload photo');
    }
    const member = mapMember(await response.json());
    cacheMember(set, orgId, userId, member);
    return member;
  },

  removeMemberAvatar: async (
    orgId: string,
    userId: string
  ): Promise<OrganizationMember | null> => {
    const response = await authFetch(
      `/api/organizations/${orgId}/members/${userId}/avatar`,
      { method: 'DELETE' }
    );
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.detail || 'Failed to remove photo');
    }
    const member = mapMember(await response.json());
    cacheMember(set, orgId, userId, member);
    return member;
  },

  removeMember: async (orgId: string, userId: string): Promise<boolean> => {
    try {
      const response = await authFetch(`/api/organizations/${orgId}/members/${userId}`, {
        method: 'DELETE',
      });
      if (!response.ok) {
        const data = await response.json();
        throw new Error(data.detail || 'Failed to remove member');
      }

      // Update cache
      set((state) => {
        const currentMembers = state.membersCache[orgId] || [];
        return {
          membersCache: {
            ...state.membersCache,
            [orgId]: currentMembers.filter((m) => m.userId !== userId),
          },
        };
      });

      return true;
    } catch (error) {
      console.error('Failed to remove member:', error);
      throw error;
    }
  },

  removeFromOrganization: async (orgId: string, userId: string): Promise<string[]> => {
    const response = await authFetch(
      `/api/organizations/${orgId}/members/${encodeURIComponent(userId)}/access`,
      { method: 'DELETE' }
    );
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.detail || 'Failed to remove this user from the organization');
    }
    set((state) => ({
      membersCache: {
        ...state.membersCache,
        [orgId]: (state.membersCache[orgId] || []).filter((m) => m.userId !== userId),
      },
    }));
    return Array.isArray(data.workspace_ids) ? data.workspace_ids : [];
  },
}));

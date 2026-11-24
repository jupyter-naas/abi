import type { SkillScope } from '@/stores/skills';
import type { WorkspaceAdministration } from './workspace-role';

/**
 * Who may write which skill, as the API decides it (services/skills): a
 * personal skill is its author's; a workspace skill is listed in other people's
 * chats, so only the workspace's admins make or change one
 * (``ManageWorkspaceSkills``), an organization skill only the organization's
 * (``UpdateOrganization``); its author may still delete either. The API is the
 * authority: this only hides what it would refuse.
 */
export interface SkillEditor extends WorkspaceAdministration {
  userId: string | null | undefined;
}

interface SkillOwnership {
  scope: SkillScope;
  userId: string;
}

const SCOPE_ORDER: SkillScope[] = ['user', 'workspace', 'organization'];

/**
 * The scopes to offer: what the editor may give, and the skill's own (``current``)
 * when editing one. A shared skill is never narrowed to a personal one: an admin
 * may have rewritten it, and a personal skill's text is applied in its creator's
 * turns (the API refuses it).
 */
export function skillScopesFor(editor: SkillEditor, current?: SkillScope): SkillScope[] {
  return SCOPE_ORDER.filter((scope) => {
    if (scope === current) return true;
    if (scope === 'user') return current === undefined;
    return scope === 'workspace' ? editor.workspaceAdmin : editor.organizationAdmin;
  });
}

export function canModifySkill(skill: SkillOwnership, editor: SkillEditor): boolean {
  if (skill.scope === 'user') return !!editor.userId && skill.userId === editor.userId;
  if (skill.scope === 'organization') return editor.organizationAdmin;
  return editor.workspaceAdmin;
}

export function canDeleteSkill(skill: SkillOwnership, editor: SkillEditor): boolean {
  return canModifySkill(skill, editor) || (!!editor.userId && skill.userId === editor.userId);
}

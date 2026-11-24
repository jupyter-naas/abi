import type { SkillScope } from '@/stores/skills';

export { isWorkspaceAdminRole } from './workspace-role';

/**
 * Who may write which skill, as the API decides it (services/skills): a
 * personal skill is its author's; a workspace or organization skill is listed
 * in other people's chats, so only admins make or change one, and its author
 * may still delete it. The API is the authority: this only hides what it would
 * refuse.
 */
export interface SkillEditor {
  userId: string | null | undefined;
  workspaceAdmin: boolean;
}

interface SkillOwnership {
  scope: SkillScope;
  userId: string;
}

export function skillScopesFor(editor: SkillEditor): SkillScope[] {
  return editor.workspaceAdmin ? ['user', 'workspace', 'organization'] : ['user'];
}

export function canModifySkill(skill: SkillOwnership, editor: SkillEditor): boolean {
  if (skill.scope === 'user') return !!editor.userId && skill.userId === editor.userId;
  return editor.workspaceAdmin;
}

export function canDeleteSkill(skill: SkillOwnership, editor: SkillEditor): boolean {
  return canModifySkill(skill, editor) || (!!editor.userId && skill.userId === editor.userId);
}

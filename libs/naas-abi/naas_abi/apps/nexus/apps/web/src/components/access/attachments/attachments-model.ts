import { msg, type Text } from '@/i18n/message';
import type { PrincipalView } from '@/lib/iam-admin/types';
import { parseScope, type ContainerStep } from '../access-scope';

/** What a person calls a principal: their name, else email, else the id. */
export function principalLabel(principal: Pick<PrincipalView, 'id' | 'display_name' | 'email' | 'name'> | null, fallback: string): string {
  if (!principal) return fallback;
  return principal.display_name || principal.email || principal.name || principal.id;
}

/** A container step's parts, as `access.attachments.scope` names them: `Organization acme`,
 *  `Workspace ws-1`, else `<type> <id>`. */
function stepKind(step: ContainerStep): string {
  if (step.service === 'nexus' && (step.type === 'organization' || step.type === 'workspace')) return step.type;
  return 'other';
}

/** A scope in words: the platform (`abi:`), a container (`abi:nexus:organization/<org>`, its
 *  workspace `.../nexus:workspace/<ws>`), below one (`<container>/*`), or everywhere (null).
 *  What is not a scope is shown as written. */
export function scopeLabel(scope: string | null): Text {
  if (scope === null) return msg('access.attachments.scope.everywhere');
  const parsed = parseScope(scope);
  if (!parsed) return scope;
  const { containers, below } = parsed;
  if (containers.length === 0) return msg('access.attachments.scope.platform');
  const last = containers[containers.length - 1];
  const parent = containers[containers.length - 2];
  return msg('access.attachments.scope.container', {
    kind: stepKind(last),
    type: last.type,
    id: last.id,
    hasParent: parent ? 'yes' : 'no',
    parent: parent?.id ?? '',
    below: !below ? 'no' : stepKind(last) === 'organization' ? 'organization' : 'yes',
  });
}

/** The Organization field of Workspace › General: the organizations the caller may list. */

export interface OrganizationChoice {
  id: string;
  label: string;
}

/**
 * The organizations A to Z by name, the workspace's own always among them (the caller may not
 * be able to list it, or the list is not read yet): then it is named as the workspace knows it.
 * A workspace in no organization offers `noOrganization` ("No organization").
 */
export function organizationChoices(
  organizations: { id: string; name?: string | null; slug?: string | null }[],
  workspace: { organizationId?: string | null; organizationName?: string | null },
  noOrganization: string
): OrganizationChoice[] {
  const label = (org: { id: string; name?: string | null; slug?: string | null }) =>
    org.name?.trim() || org.slug?.trim() || org.id;
  const choices = organizations.map((org) => ({ id: org.id, label: label(org) }));
  const own = workspace.organizationId;
  if (!own) return [{ id: '', label: noOrganization }, ...sorted(choices)];
  if (!choices.some((choice) => choice.id === own)) {
    choices.push({ id: own, label: workspace.organizationName?.trim() || own });
  }
  return sorted(choices);
}

function sorted(choices: OrganizationChoice[]): OrganizationChoice[] {
  return [...choices].sort((a, b) => a.label.localeCompare(b.label));
}

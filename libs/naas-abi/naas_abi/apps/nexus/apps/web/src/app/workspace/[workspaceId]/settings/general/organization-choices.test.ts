import { describe, expect, it } from 'vitest';
import { organizationChoices } from './organization-choices';

describe('organizationChoices', () => {
  it('lists the organizations A to Z by name', () => {
    const choices = organizationChoices(
      [
        { id: 'org-b', name: 'Beta' },
        { id: 'org-a', name: 'Alpha' },
      ],
      { organizationId: 'org-b' }
    );
    expect(choices).toEqual([
      { id: 'org-a', label: 'Alpha' },
      { id: 'org-b', label: 'Beta' },
    ]);
  });

  it("keeps the workspace's own organization when the list lacks it, named as the workspace knows it", () => {
    const choices = organizationChoices([], { organizationId: 'org-x', organizationName: 'Xeno' });
    expect(choices).toEqual([{ id: 'org-x', label: 'Xeno' }]);
  });

  it('names an organization by its slug, then its id, when it has no name', () => {
    const choices = organizationChoices(
      [
        { id: 'org-1', name: '', slug: 'one' },
        { id: 'org-2', name: null, slug: null },
      ],
      { organizationId: 'org-1' }
    );
    expect(choices.map((c) => c.label)).toEqual(['one', 'org-2']);
  });

  it('offers "No organization" for a workspace in none', () => {
    const choices = organizationChoices([{ id: 'org-a', name: 'Alpha' }], {});
    expect(choices[0]).toEqual({ id: '', label: 'No organization' });
  });
});

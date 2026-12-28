import { describe, expect, it } from 'vitest';
import { shellBrandColors } from './shell-brand';
import type { Workspace } from '@/stores/workspace';

const workspace = (theme?: Partial<Workspace['theme']>) => ({ id: 'ws-1', theme }) as unknown as Workspace;

describe('shellBrandColors (#2063)', () => {
  it("keeps the platform's colors while the workspace is not known: none of Nexus's own", () => {
    expect(shellBrandColors(undefined)).toBeNull();
  });

  it("gives the workspace's colors once it is known", () => {
    expect(shellBrandColors(workspace({ primaryColor: '#0072ce', accentColor: '#ff0000' }))).toEqual({
      primary: '#0072ce',
      accent: '#ff0000',
    });
    // Its accent defaults to its primary.
    expect(shellBrandColors(workspace({ primaryColor: '#0072ce' }))).toEqual({ primary: '#0072ce', accent: '#0072ce' });
  });

  it('keeps the default of a workspace without colors of its own', () => {
    expect(shellBrandColors(workspace())).toEqual({ primary: '#22c55e', accent: '#22c55e' });
  });
});

'use client';

/**
 * The Work pages share one keyboard registry ("?" lists the keys of the page open). The feature
 * gate is the workspace layout's: with `work` off, each Work URL goes to the "not available" page.
 */
import type { ReactNode } from 'react';
import { WorkShortcutsProvider } from '@/components/work/work-shortcuts';

export default function WorkLayout({ children }: { children: ReactNode }) {
  return <WorkShortcutsProvider>{children}</WorkShortcutsProvider>;
}

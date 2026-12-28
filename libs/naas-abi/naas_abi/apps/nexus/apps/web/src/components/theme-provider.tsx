'use client';

import * as React from 'react';
import { ThemeProvider as NextThemesProvider, useTheme } from 'next-themes';
import { themeColorFor } from '@/lib/web-app-manifest';

/**
 * The browser bar takes the background of the theme the page shows (light, dark, or the
 * system's when set to follow it): the `theme-color` metas follow the theme shown (`forcedTheme`, else `resolvedTheme`). Next
 * renders them again on each navigation (with the server's colour), so they are set
 * again whenever the head changes.
 */
function ThemeColorSync() {
  const { resolvedTheme, forcedTheme } = useTheme();
  const theme = forcedTheme ?? resolvedTheme;
  React.useEffect(() => {
    const color = themeColorFor(theme);
    const apply = () => {
      document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]').forEach((meta) => {
        if (meta.content !== color) meta.content = color;
      });
    };
    apply();
    const observer = new MutationObserver(apply);
    observer.observe(document.head, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, [theme]);
  return null;
}

export function ThemeProvider({
  children,
  ...props
}: React.ComponentProps<typeof NextThemesProvider>) {
  return (
    <NextThemesProvider {...props}>
      <ThemeColorSync />
      {children}
    </NextThemesProvider>
  );
}

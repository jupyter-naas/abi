import { readdirSync, statSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const API_DIR = path.dirname(new URL(import.meta.url).pathname);

/** Every `route.ts` under `src/app/api`, as its URL path. */
function serverRoutes(dir = API_DIR, prefix = '/api'): string[] {
  const routes: string[] = [];
  for (const name of readdirSync(dir)) {
    const full = path.join(dir, name);
    if (statSync(full).isDirectory()) routes.push(...serverRoutes(full, `${prefix}/${name}`));
    else if (name === 'route.ts') routes.push(prefix);
  }
  return routes.sort();
}

describe('the web app server routes', () => {
  it('has no proxy of the API: the browser calls the API itself (#904, G9)', () => {
    const routes = serverRoutes();
    expect(routes).not.toContain('/api/transcribe');
    expect(routes).not.toContain('/api/speech');
  });

  it('serves only the routes that fetch for a page behind a web pass, and the pass itself', () => {
    // A new server route is a new surface on the web origin: it must be one of these
    // kinds, each checked in middleware.ts (web pass) or by its own Bearer check.
    for (const route of serverRoutes()) {
      const known =
        route === '/api/web-pass' ||
        route === '/api/image-data' ||
        route === '/api/link-preview' ||
        route.startsWith('/api/maps/');
      expect(known, route).toBe(true);
    }
  });
});

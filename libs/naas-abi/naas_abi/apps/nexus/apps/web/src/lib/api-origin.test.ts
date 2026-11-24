import { describe, expect, it } from 'vitest';

import { apiOrigin, isApiUrl } from './api-origin';

const API = 'https://api.nexus.example';
const WEB = 'https://nexus.example/workspace/w/chat';

describe('the API origin', () => {
  it('is the origin of the API base, or of this page when the base is relative', () => {
    expect(apiOrigin(API, WEB)).toBe('https://api.nexus.example');
    expect(apiOrigin(`${API}/prefix/`, WEB)).toBe('https://api.nexus.example');
    expect(apiOrigin('', WEB)).toBe('https://nexus.example');
    expect(apiOrigin('/', WEB)).toBe('https://nexus.example');
    expect(apiOrigin('', undefined)).toBeNull();
  });

  it('compares parsed origins, never prefixes', () => {
    for (const url of [
      `${API}/api/files/a.pdf`,
      `${API}:443/api/files/a.pdf`,
      'HTTPS://API.NEXUS.EXAMPLE/api/files/a.pdf',
      '/api/files/a.pdf',
    ]) {
      expect(isApiUrl(url, API, WEB), url).toBe(true);
    }
    for (const url of [
      'https://api.nexus.example.attacker.example/x.pdf',
      'https://api.nexus.example@attacker.example/x.pdf',
      'https://api.nexus.example:8443/x.pdf',
      'http://api.nexus.example/x.pdf',
      '//attacker.example/x.pdf',
      '/\\attacker.example/x.pdf',
      'https://nexus.example/x.pdf',
      'javascript:alert(1)',
      'https://[not-a-host/x.pdf',
    ]) {
      expect(isApiUrl(url, API, WEB), url).toBe(false);
    }
  });

  it('takes this page for the API when the API base is relative', () => {
    expect(isApiUrl('https://nexus.example/api/files/a.pdf', '', WEB)).toBe(true);
    expect(isApiUrl('/api/files/a.pdf', '', WEB)).toBe(true);
    expect(isApiUrl('https://attacker.example/api/files/a.pdf', '', WEB)).toBe(false);
  });
});

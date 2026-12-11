import { afterEach, describe, expect, it, vi } from 'vitest';
import { errorReport } from './error-report';

afterEach(() => vi.unstubAllEnvs());

const error = Object.assign(new Error('relation "secrets" does not exist'), {
  stack: 'Error: relation "secrets" does not exist\n    at /app/apps/web/.next/server/chunks/123.js:4:2',
});

describe('errorReport (#904, Gn6)', () => {
  it('says nothing of the error in production', () => {
    vi.stubEnv('NODE_ENV', 'production');
    const report = errorReport(error);
    expect(report.details).toBeNull();
    expect(JSON.stringify(report)).not.toContain('secrets');
    expect(JSON.stringify(report)).not.toContain('.next/server');
    expect(report.message).toMatch(/something went wrong/i);
  });

  it('keeps the digest Next gives a server error, to find it in the logs', () => {
    vi.stubEnv('NODE_ENV', 'production');
    expect(errorReport(Object.assign(new Error('x'), { digest: '12345' })).message).toContain('12345');
  });

  it('shows the message and stack in development', () => {
    vi.stubEnv('NODE_ENV', 'development');
    const report = errorReport(error);
    expect(report.message).toBe('relation "secrets" does not exist');
    expect(report.details).toContain('chunks/123.js');
  });
});

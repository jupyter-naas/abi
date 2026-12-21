import { describe, expect, it } from 'vitest';
import { testTranslator } from '@/i18n/testing';
import type { Text } from '@/i18n/message';
import { BFO_BUCKET_BY_TYPE, bfoBucketName, bfoBucketTag } from './bfo-buckets';

const en = testTranslator('en');
const fr = testTranslator('fr');
const english = (value: Text) => (typeof value === 'string' ? value : en(value.key as never, value.values as never));
const french = (value: Text) => (typeof value === 'string' ? value : fr(value.key as never, value.values as never));

describe('a bucket as the charts name it', () => {
  it('reads its type and its question, GDC as Information', () => {
    expect(bfoBucketName(BFO_BUCKET_BY_TYPE.Process, english)).toBe('Process (What)');
    expect(bfoBucketName(BFO_BUCKET_BY_TYPE.GDC, english)).toBe('Information (How we know)');
    expect(bfoBucketName(BFO_BUCKET_BY_TYPE.Unknown, english)).toBe('Unknown');
    expect(bfoBucketName(BFO_BUCKET_BY_TYPE.Entity, english)).toBe('Entity');
  });

  it('tags a bucket with its question first, in the page language', () => {
    expect(bfoBucketTag(BFO_BUCKET_BY_TYPE['Material Entity'], english)).toBe('Who · Material Entity');
    expect(bfoBucketTag(BFO_BUCKET_BY_TYPE.Process, french)).toBe('Quoi · Processus');
  });
});

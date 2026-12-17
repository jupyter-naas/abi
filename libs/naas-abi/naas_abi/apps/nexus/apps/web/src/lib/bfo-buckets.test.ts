import { describe, expect, it } from 'vitest';
import { BFO_BUCKET_BY_TYPE, bfoBucketName } from './bfo-buckets';

describe('a bucket as the charts name it', () => {
  it('reads its type and its question, GDC as Information', () => {
    expect(bfoBucketName(BFO_BUCKET_BY_TYPE.Process)).toBe('Process (What)');
    expect(bfoBucketName(BFO_BUCKET_BY_TYPE.GDC)).toBe('Information (How we know)');
    expect(bfoBucketName(BFO_BUCKET_BY_TYPE.Unknown)).toBe('Unknown');
  });
});

import { describe, expect, it } from 'vitest';
import { BFO_BUCKET_BY_TYPE } from '@/lib/bfo-buckets';
import { instanceRows } from './graphs-instances-table';

const hit = (uri: string, graph: string) => ({ uri, label: '', kind: 'individual' as const, class_uri: 'https://example.org/Person', class_label: 'Person', graph_uri: graph, instance_count: 0 });

describe('the Instances table of several graphs', () => {
  it("names each row's graph, and its bucket from its class", () => {
    const rows = instanceRows(
      [hit('https://example.org/alice', 'https://example.org/graph/sales'), hit('https://example.org/bob', 'https://example.org/graph/hr')],
      () => BFO_BUCKET_BY_TYPE['Material Entity'],
      { 'https://example.org/graph/sales': 'Sales' },
    );
    expect(rows.map((row) => [row.label, row.graphLabel, row.bucket.type])).toEqual([
      ['alice', 'Sales', 'Material Entity'],
      ['bob', 'hr', 'Material Entity'],
    ]);
    expect(new Set(rows.map((row) => row.key)).size).toBe(2);
  });
});

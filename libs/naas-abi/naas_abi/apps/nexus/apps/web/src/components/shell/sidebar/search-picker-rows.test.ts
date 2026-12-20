import { describe, expect, it } from 'vitest';
import { pickerRows, SELECTED_PREVIEW } from './search-picker';

const items = ['a', 'b', 'c', 'd', 'e', 'f'].map(value => ({ value, label: value.toUpperCase() }));

describe('a cumulative picker', () => {
  it('lists the items as they come while nothing is picked', () => {
    expect(pickerRows(items, [], false)).toEqual({ selected: [], hidden: 0, rest: items });
  });

  it('shows the picks on top, the first three until See more, then the others', () => {
    const rows = pickerRows(items, ['f', 'b', 'd', 'e'], false);
    expect(rows.selected.map(item => item.value)).toEqual(['b', 'd', 'e']);
    expect(rows.selected).toHaveLength(SELECTED_PREVIEW);
    expect(rows.hidden).toBe(1);
    expect(rows.rest.map(item => item.value)).toEqual(['a', 'c']);
    const all = pickerRows(items, ['f', 'b', 'd', 'e'], true);
    expect(all.selected.map(item => item.value)).toEqual(['b', 'd', 'e', 'f']);
    expect(all.hidden).toBe(0);
  });
});

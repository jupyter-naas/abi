import { describe, expect, it } from 'vitest';
import {
  addItem,
  failingSlides,
  itemPlace,
  moveItem,
  plainText,
  presetFor,
  removeItem,
  setItemField,
  setSlot,
  type DeckDocument,
  type LayoutEntry,
} from '@/lib/slides-deck';
import {
  changedSlots,
  commitTyped,
  duplicateSlideOf,
  fillRequired,
  indexLayouts,
  layoutChangeSummary,
  needsPicture,
  reportMarks,
  slotEditState,
  slotLabel,
  slotName,
  unplacedViolations,
  valueSummary,
  type StarterWords,
} from './slides-editor-model';

const LAYOUTS: LayoutEntry[] = [
  {
    id: 'cover',
    name: 'Cover',
    role: 'cover',
    description: '',
    slots: { title: { kind: 'title', required: true, capacity: 41 }, subtitle: { kind: 'subtitle', required: false, capacity: 80 } },
  },
  {
    id: 'agenda',
    name: 'Agenda',
    role: 'agenda',
    description: '',
    slots: { title: { kind: 'title', required: true, capacity: 95 }, items: { kind: 'bullets', required: true, min_items: 1, capacity: 56 } },
  },
  {
    id: 'section',
    name: 'Section',
    role: 'section',
    description: '',
    slots: { title: { kind: 'title', required: true }, tab_label: { kind: 'caption', required: false, shown: 'tabs', capacity: 18 } },
  },
  {
    id: 'one-column',
    name: 'One column',
    role: 'content',
    description: '',
    slots: { title: { kind: 'title', required: true, capacity: 95 }, body: { kind: 'text', required: true, capacity: 480 } },
  },
  {
    id: 'text-picture',
    name: 'Text and picture',
    role: 'content',
    description: '',
    slots: {
      title: { kind: 'title', required: true },
      body: { kind: 'text', required: true },
      picture: { kind: 'image', required: true },
    },
  },
  {
    id: 'graph',
    name: 'Graph',
    role: 'content',
    description: '',
    slots: {
      title: { kind: 'title', required: true },
      arrangement: { kind: 'choice', required: false, choices: ['hub', 'chain', 'grid'] },
      nodes: {
        kind: 'items',
        required: true,
        min_items: 3,
        max_items: 6,
        arranged_by: 'arrangement',
        fields: { label: { required: true, capacity: 18 }, text: { required: false, capacity: 69 } },
        presets: [
          { id: 'hub-3', arrangement: 'hub', count: 3, capacities: { label: 20, text: 70 } },
          { id: 'hub-4', arrangement: 'hub', count: 4, capacities: { label: 19, text: 60 } },
          { id: 'chain-3', arrangement: 'chain', count: 3, capacities: { label: 22, text: 80 } },
        ],
      },
    },
  },
  {
    id: 'org-chart',
    name: 'Organization chart',
    role: 'content',
    description: '',
    slots: {
      title: { kind: 'title', required: true },
      people: {
        kind: 'tree',
        required: true,
        fields: { name: { required: true }, role: { required: false } },
        presets: [{ id: 'tree-2', children: 2, grandchildren: 0 }, { id: 'tree-3', children: 3, grandchildren: 0 }],
      },
    },
  },
];
const INDEX = indexLayouts(LAYOUTS);
const WORDS: StarterWords = {
  title: (n) => `Untitled slide ${n}`,
  text: 'Your text',
  heading: 'Heading',
  figure: '0',
  caption: 'Caption',
  item: (n) => `Item ${n}`,
};

const DECK: DeckDocument = {
  version: 1,
  theme: 'default',
  slides: [
    { id: 's1', layout: 'cover', slots: { title: 'Q3 review' } },
    { id: 's2', layout: 'agenda', slots: { title: 'Agenda', items: ['Results'] } },
    { id: 's3', layout: 'section', slots: { title: 'Results' } },
    {
      id: 's4',
      layout: 'graph',
      slots: { title: 'Teams', nodes: [{ label: 'A' }, { label: 'B' }, { label: 'C' }] },
    },
  ],
};

describe('what the preview may edit', () => {
  it('names each slot with its capacity; the agenda entries and the tab label are not typed in', () => {
    const state = slotEditState(DECK, INDEX, { title: 'Add a title' });
    expect(state.slides.s1.slots.title).toEqual({ kind: 'title', capacity: 41, editable: true });
    expect(state.slides.s2.slots.items.editable).toBe(false);
    expect(state.slides.s3.slots.tab_label).toBeUndefined();
    // A structured slot's fields count against the slide's own preset.
    expect(state.slides.s4.slots.nodes.fields).toEqual({ label: 20, text: 70 });
    const chain = setSlot(DECK, 's4', 'arrangement', 'chain');
    expect(slotEditState(chain, INDEX, {}).slides.s4.slots.nodes.fields).toEqual({ label: 22, text: 80 });
  });

  it('puts a typed value in its slot, item or field; an empty one clears the slot', () => {
    const titled = commitTyped(DECK, { slide: 's1', slot: 'subtitle', kind: 'subtitle', item: null, field: null, index: null }, 'Where we stand');
    expect(titled.slides[0].slots.subtitle).toBe('Where we stand');
    expect(DECK.slides[0].slots.subtitle).toBeUndefined();
    const cleared = commitTyped(titled, { slide: 's1', slot: 'subtitle', kind: 'subtitle', item: null, field: null, index: null }, '  ');
    expect(cleared.slides[0].slots).not.toHaveProperty('subtitle');
    const field = commitTyped(DECK, { slide: 's4', slot: 'nodes', kind: 'items', item: '2', field: 'text', index: null }, 'Pipelines');
    expect(field.slides[3].slots.nodes).toEqual([{ label: 'A' }, { label: 'B', text: 'Pipelines' }, { label: 'C' }]);
  });
});

describe('items, the preset following', () => {
  it('adds, moves and removes items while a preset places them', () => {
    const view = LAYOUTS[5].slots.nodes;
    const four = addItem(DECK, 's4', 'nodes', 'items', '1', { label: 'New' });
    expect((four.slides[3].slots.nodes as unknown[]).length).toBe(4);
    expect(presetFor(view, four.slides[3].slots.nodes, 'hub')?.id).toBe('hub-4');
    const moved = moveItem(four, 's4', 'nodes', 'items', '2', 1);
    expect((moved.slides[3].slots.nodes as Array<{ label: string }>).map((n) => n.label)).toEqual(['A', 'B', 'New', 'C']);
    const two = removeItem(DECK, 's4', 'nodes', 'items', '1');
    expect(presetFor(view, two.slides[3].slots.nodes, 'hub')).toBeNull();
    expect(itemPlace(moved.slides[3], 'nodes', 'items', '3')).toEqual({ index: 2, count: 4 });
  });

  it('edits a tree: a person beside, under, removed with the people under them', () => {
    const tree: DeckDocument = {
      ...DECK,
      slides: [{ id: 's5', layout: 'org-chart', slots: { title: 'Who', people: { name: 'Ada', children: [{ name: 'Alan' }, { name: 'Grace' }] } } }],
    };
    const beside = addItem(tree, 's5', 'people', 'tree', '1', { name: 'Linus' });
    expect((beside.slides[0].slots.people as { children: Array<{ name: string }> }).children.map((c) => c.name)).toEqual([
      'Alan',
      'Linus',
      'Grace',
    ]);
    const under = addItem(tree, 's5', 'people', 'tree', '2', { name: 'Barbara' }, { under: true });
    expect((under.slides[0].slots.people as { children: Array<{ children?: unknown[] }> }).children[1].children).toEqual([{ name: 'Barbara' }]);
    const field = setItemField(tree, 's5', 'people', 'tree', '2', 'role', 'Data');
    expect((field.slides[0].slots.people as { children: Array<Record<string, string>> }).children[1].role).toBe('Data');
    expect(removeItem(tree, 's5', 'people', 'tree', 'root')).toBe(tree);
  });
});

describe('new slides and layout changes', () => {
  it('fills what a layout requires with words to type over, a title the deck has not used', () => {
    expect(fillRequired(INDEX['one-column'], {}, DECK, INDEX, WORDS)).toEqual({ title: 'Untitled slide 5', body: 'Your text' });
    const graph = fillRequired(INDEX.graph, {}, DECK, INDEX, WORDS);
    expect(graph.nodes).toEqual([{ label: 'Item 1' }, { label: 'Item 2' }, { label: 'Item 3' }]);
    expect(fillRequired(INDEX['org-chart'], {}, DECK, INDEX, WORDS).people).toEqual({
      name: 'Item 1',
      children: [{ name: 'Item 2' }, { name: 'Item 3' }],
    });
    // The agenda's entries are the write path's; a picture is the person's to pick.
    expect(fillRequired(INDEX.agenda, {}, DECK, INDEX, WORDS)).toEqual({ title: 'Untitled slide 5' });
    expect(needsPicture(INDEX['text-picture'])).toBe('picture');
    expect(fillRequired(INDEX['text-picture'], {}, DECK, INDEX, WORDS)).not.toHaveProperty('picture');
  });

  it("applies the server's mapping of a layout change and says what is dropped", () => {
    const slide = { id: 's9', layout: 'one-column', slots: { title: 'Revenue', body: 'Up **12 %**', source: 'Finance' } };
    expect(changedSlots(slide, { moved: { body: 'left' }, dropped: ['source'] })).toEqual({ title: 'Revenue', left: 'Up **12 %**' });
    expect(layoutChangeSummary({ ...slide, slots: { ...slide.slots, lead: '' } }, { moved: { body: 'left' }, dropped: ['source', 'lead'] })).toEqual({
      kept: ['title'],
      moved: [{ from: 'body', to: 'left' }],
      dropped: ['source'],
    });
    expect(slotLabel('left_body')).toBe('Left body');
    expect(valueSummary('Up **12 %** in [every region](https://example.org)')).toBe('Up 12 % in every region');
    expect(valueSummary({ src: 'operations/slides/x/assets/a.png', alt: 'The team' })).toBe('The team');
  });

  it('names a slot in plain words: its label, a numbered family, else its words', () => {
    const labels: Record<string, string> = { left: 'Left column', items: 'Agenda entries', header_n: 'Heading {n}' };
    const words = {
      has: (key: string) => key in labels,
      say: (key: string, values?: { n: number }) => labels[key].replace('{n}', String(values?.n ?? '')),
    };
    expect(slotName('left', words)).toBe('Left column');
    expect(slotName('items', words)).toBe('Agenda entries');
    expect(slotName('header_2', words)).toBe('Heading 2');
    expect(slotName('tab_label', words)).toBe('Tab label');
  });

  it('duplicates a slide under the next free id, its title made unique', () => {
    const copy = duplicateSlideOf(DECK, 's3', INDEX.section);
    expect(copy.slides.map((s) => s.id)).toEqual(['s1', 's2', 's3', 's5', 's4']);
    expect(copy.slides[3].slots.title).toBe('Results (2)');
  });
});

describe('the report, slide by slide', () => {
  const report = {
    ok: false,
    violations: [
      { level: 'schema', rule: 'capacity', message: 'slide s1, slot title: 52 characters, capacity 41', slide: 's1', slot: 'title', item: null, limit: 41, actual: 52 },
      { level: 'structure', rule: 'required', message: 'slide s9, slot body: required', slide: 's9', slot: 'body', item: null, limit: null, actual: null },
    ],
  };

  it('places what it can at its box, and says the rest', () => {
    expect(reportMarks(report, DECK)).toEqual([{ slide: 's1', slot: 'title', item: null, message: '52 characters, capacity 41' }]);
    expect(unplacedViolations(report, DECK)).toEqual(['slide s9, slot body: required']);
    expect(failingSlides(report)).toEqual(['s1', 's9']);
  });

  it('counts what a reader sees, as the server does', () => {
    expect(plainText('**Bold** and *italic* [link](https://example.org)')).toBe('Bold and italic link');
    expect(plainText('One\n\n- two\n- three')).toBe('One\ntwo\nthree');
    expect(plainText('1\\. not a list')).toBe('1. not a list');
  });
});

import { describe, expect, it } from 'vitest';
import { msg } from '@/i18n/message';
import { testText } from '@/i18n/testing';

/** A label in English: a message of the catalog translated, a name as it is. */
const en = testText();

import {
  DEFAULT_TEMPLATE_PREVIEW,
  resolveSlidesTemplateId,
  slidesHomeTemplateCards,
  slidesTemplateMenuRows,
  templateAssetLabel,
  templateDisplayName,
  templateNamespace,
  templateNamespaceLabel,
  templatePreviewColors,
  templateSlideLabel,
  templateNamespacesAreAmbiguous,
} from './slides-templates';

describe('templateSlideLabel', () => {
  it('joins eyebrow and title', () => {
    expect(en(templateSlideLabel({ eyebrow: 'Agenda', title: 'What we will cover' }))).toBe(
      'Agenda: What we will cover',
    );
  });

  it('uses title when eyebrow matches', () => {
    expect(en(templateSlideLabel({ eyebrow: 'Context', title: 'Context' }))).toBe('Context');
  });

  it('falls back to untitled', () => {
    expect(en(templateSlideLabel({ eyebrow: '', title: '' }))).toBe('Untitled slide');
  });
});

describe('templateAssetLabel', () => {
  it('marks embedded assets', () => {
    expect(en(templateAssetLabel({ name: 'hero', kind: 'embedded' }))).toBe('hero (embedded)');
  });
});

describe('templateNamespace', () => {
  it('prefers the source the API reported', () => {
    expect(templateNamespace({ id: 'abi/minimal-light-v1', source: 'acme' })).toBe('acme');
  });

  it('reads the prefix off the id when the API sent no source', () => {
    expect(templateNamespace({ id: 'acme/house-style-v1' })).toBe('acme');
  });

  it('leaves a bare id unnamespaced', () => {
    expect(templateNamespace({ id: 'minimal-light-v1' })).toBe('');
  });
});

describe('templateNamespacesAreAmbiguous', () => {
  it('is false when every template comes from one source', () => {
    expect(
      templateNamespacesAreAmbiguous([
        { id: 'abi/minimal-light-v1', source: 'abi' },
        { id: 'abi/pitch-dark-v1', source: 'abi' },
      ]),
    ).toBe(false);
  });

  it('is true once a second source contributes', () => {
    expect(
      templateNamespacesAreAmbiguous([
        { id: 'abi/minimal-light-v1', source: 'abi' },
        { id: 'acme/house-style-v1', source: 'acme' },
      ]),
    ).toBe(true);
  });

  it('is false for an empty catalog', () => {
    expect(templateNamespacesAreAmbiguous([])).toBe(false);
  });
});

describe('templateNamespaceLabel', () => {
  it('uses the known source names', () => {
    expect(templateNamespaceLabel('abi')).toBe('ABI');
    expect(templateNamespaceLabel('acme')).toBe('Acme');
  });

  it('title-cases an unknown slug', () => {
    expect(templateNamespaceLabel('acme-house')).toBe('Acme House');
  });
});

describe('slidesHomeTemplateCards', () => {
  it('leaves Blank to the server default while the catalog is empty', () => {
    expect(slidesHomeTemplateCards([])).toEqual([
      { id: '', label: msg('documents.office.templates.blank'), blank: true },
    ]);
  });

  it('puts Blank (the flagged default) first, then catalog names in source order', () => {
    const cards = slidesHomeTemplateCards([
      { id: 'acme/industry-v2', name: 'Industry' },
      { id: 'abi/default', name: 'Default', is_default: true },
      { id: 'acme/house', name: 'House' },
    ]);
    expect(cards.map((card) => en(card.label))).toEqual(['Blank', 'Industry', 'House']);
    expect(cards[0]?.id).toBe('abi/default');
    expect(cards[1]?.id).toBe('acme/industry-v2');
    expect(cards.every((card) => !en(card.label).includes('/'))).toBe(true);
  });
});

describe('resolveSlidesTemplateId', () => {
  it('prefers the asked id, then the flagged default, then the first row', () => {
    const rows = [{ id: 'acme/house' }, { id: 'abi/default', is_default: true }];
    expect(resolveSlidesTemplateId(rows, 'acme/other')).toBe('acme/other');
    expect(resolveSlidesTemplateId(rows)).toBe('abi/default');
    expect(resolveSlidesTemplateId([{ id: 'acme/house' }])).toBe('acme/house');
    expect(resolveSlidesTemplateId([])).toBeUndefined();
  });
});

describe('slidesTemplateMenuRows', () => {
  it('lists names only when every seed is from one source', () => {
    const rows = slidesTemplateMenuRows([
      { id: 'abi/minimal-light-v1', source: 'abi', name: 'Minimal Light', preview_accent: '#111' },
      { id: 'abi/pitch-dark-v1', source: 'abi', name: 'Pitch Dark', preview_accent: '#222' },
    ]);
    expect(rows).toEqual([
      { kind: 'template', id: 'abi/minimal-light-v1', label: 'Minimal Light', swatch: '#111' },
      { kind: 'template', id: 'abi/pitch-dark-v1', label: 'Pitch Dark', swatch: '#222' },
    ]);
  });

  it('inserts source headings instead of prefixing each row', () => {
    const rows = slidesTemplateMenuRows([
      { id: 'abi/minimal-light-v1', source: 'abi', name: 'Minimal Light' },
      {
        id: 'acme/industry-v2',
        source: 'acme',
        name: 'Industry',
      },
    ]);
    expect(rows.map((row) => row.label)).toEqual([
      'ABI',
      'Minimal Light',
      'Acme',
      'Industry',
    ]);
    expect(rows.every((row) => !row.label.includes('/'))).toBe(true);
    expect(rows.find((row) => row.kind === 'template' && row.label === 'Industry')?.id).toBe(
      'acme/industry-v2',
    );
  });
});

describe('templatePreviewColors', () => {
  const catalog = [
    {
      id: 'abi/minimal-light-v1',
      preview_bg: '#f7f6f3',
      preview_panel: '#ffffff',
      preview_accent: '#1a1a1a',
      preview_ink: '#1a1a1a',
    },
  ];

  it('matches a namespaced id or a bare stem', () => {
    expect(templatePreviewColors('abi/minimal-light-v1', catalog).preview_bg).toBe('#f7f6f3');
    expect(templatePreviewColors('minimal-light-v1', catalog).preview_accent).toBe('#1a1a1a');
  });

  it('falls back to seed defaults', () => {
    expect(templatePreviewColors('missing', catalog)).toEqual(DEFAULT_TEMPLATE_PREVIEW);
    expect(templatePreviewColors('', [])).toEqual(DEFAULT_TEMPLATE_PREVIEW);
  });
});

describe('templateDisplayName', () => {
  const catalog = [
    { id: 'abi/minimal-light-v1', name: 'Minimal Light' },
    { id: 'acme/industry-v2', name: 'Industry' },
  ];

  it('resolves a namespaced id or a bare stem', () => {
    expect(templateDisplayName('acme/industry-v2', catalog)).toBe('Industry');
    expect(templateDisplayName('industry-v2', catalog)).toBe('Industry');
  });

  it('omits unknown or empty ids instead of inventing a name', () => {
    expect(templateDisplayName('missing', catalog)).toBeNull();
    expect(templateDisplayName('', catalog)).toBeNull();
    expect(templateDisplayName(null, catalog)).toBeNull();
  });
});

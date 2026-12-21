import { describe, expect, it } from 'vitest';
import { createTranslator } from 'next-intl';
import en from '../../../messages/en.json';
import { sectionsEmptyStateCopy } from './documents-empty-state';

const t = createTranslator({ locale: 'en', messages: en, namespace: 'chat.emptyState' });

describe('sectionsEmptyStateCopy', () => {
  it('names the pane agent and omits an unknown template', () => {
    expect(sectionsEmptyStateCopy({ firstName: 'Admin', agentName: 'Abi' }, t)).toBe(
      'Hello, Admin. I am Abi. Tell me the topic and I will write the documents.',
    );
  });

  it('adds a catalog template name when one is known', () => {
    expect(
      sectionsEmptyStateCopy({
        firstName: 'Admin',
        agentName: 'Abi',
        templateName: 'Consulting',
      }, t),
    ).toBe(
      'Hello, Admin. I am Abi. This is a Consulting document. Tell me the topic and I will write the documents.',
    );
  });

  it('names Documents when that agent is bound', () => {
    expect(sectionsEmptyStateCopy({ firstName: 'Admin', agentName: 'Documents' }, t)).toBe(
      'Hello, Admin. I am Documents. Tell me the topic and I will write the documents.',
    );
  });

  it('skips I am when the pane has no agent name', () => {
    expect(sectionsEmptyStateCopy({ firstName: 'Admin' }, t)).toBe(
      'Hello, Admin. Tell me the topic and I will write the documents.',
    );
  });
});

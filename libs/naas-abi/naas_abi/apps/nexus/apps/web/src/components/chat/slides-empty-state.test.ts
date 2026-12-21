import { describe, expect, it } from 'vitest';
import { createTranslator } from 'next-intl';
import en from '../../../messages/en.json';
import { slidesEmptyStateCopy } from './slides-empty-state';

const t = createTranslator({ locale: 'en', messages: en, namespace: 'chat.emptyState' });

describe('slidesEmptyStateCopy', () => {
  it('names the pane agent and omits an unknown template', () => {
    expect(slidesEmptyStateCopy({ firstName: 'Admin', agentName: 'Abi' }, t)).toBe(
      'Hello, Admin. I am Abi. Tell me the topic and I will write the slides.',
    );
  });

  it('adds a catalog template name when one is known', () => {
    expect(
      slidesEmptyStateCopy({
        firstName: 'Admin',
        agentName: 'Abi',
        templateName: 'Consulting',
      }, t),
    ).toBe(
      'Hello, Admin. I am Abi. This is a Consulting deck. Tell me the topic and I will write the slides.',
    );
  });

  it('names Slides when that agent is bound', () => {
    expect(slidesEmptyStateCopy({ firstName: 'Admin', agentName: 'Slides' }, t)).toBe(
      'Hello, Admin. I am Slides. Tell me the topic and I will write the slides.',
    );
  });

  it('skips I am when the pane has no agent name', () => {
    expect(slidesEmptyStateCopy({ firstName: 'Admin' }, t)).toBe(
      'Hello, Admin. Tell me the topic and I will write the slides.',
    );
  });
});

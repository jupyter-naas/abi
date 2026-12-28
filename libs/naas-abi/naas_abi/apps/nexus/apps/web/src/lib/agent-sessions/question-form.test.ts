// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { contentSummary, initialValues, questionContent, questionFields } from './question-form';
import type { QuestionSchema } from './reducer';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

const schema: QuestionSchema = {
  type: 'object',
  properties: {
    colour: { type: 'string', title: 'Colour' },
    size: { type: 'integer' },
    weight: { type: 'number' },
    ok: { type: 'boolean', default: true },
    pick: { type: 'string', enum: ['a', 'b'], enumNames: ['Option A', 'Option B'] },
  },
  required: ['colour'],
};

describe('question form', () => {
  it('has a field for each property', () => {
    expect(questionFields(schema).map((f) => [f.name, f.type, f.label, f.required])).toEqual([
      ['colour', 'string', 'Colour', true],
      ['size', 'integer', 'size', false],
      ['weight', 'number', 'weight', false],
      ['ok', 'boolean', 'ok', false],
      ['pick', 'enum', 'pick', false],
    ]);
    expect(questionFields(schema)[4].options).toEqual([
      { value: 'a', label: 'Option A' },
      { value: 'b', label: 'Option B' },
    ]);
    expect(questionFields(null)).toEqual([]);
  });

  it('starts from the defaults', () => {
    expect(initialValues(schema)).toEqual({ colour: '', size: '', weight: '', ok: true, pick: '' });
  });

  it('gives the content, with numbers as numbers', () => {
    expect(questionContent(schema, { colour: ' red ', size: '3', weight: '1.5', ok: false, pick: 'b' })).toEqual({
      content: { colour: 'red', size: 3, weight: 1.5, ok: false, pick: 'b' },
    });
  });

  it('says what is missing or wrong', () => {
    expect(questionContent(schema, { colour: '', size: '1.5', weight: 'x', ok: true, pick: '' })).toEqual({
      errors: { colour: 'Required', size: 'A whole number', weight: 'A number' },
    });
  });

  it('says an answer in a line', () => {
    expect(contentSummary({ colour: 'red', size: 3 })).toBe('colour: red, size: 3');
    expect(contentSummary(null)).toBe('');
  });
});

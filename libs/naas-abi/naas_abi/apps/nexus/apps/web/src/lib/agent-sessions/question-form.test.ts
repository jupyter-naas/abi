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
      { value: 'a', label: 'Option A', about: null },
      { value: 'b', label: 'Option B', about: null },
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

describe('answers with a title', () => {
  const schema = {
    type: 'object',
    required: ['reader', 'parts'],
    properties: {
      reader: { type: 'string', title: 'Who reads it', oneOf: [{ const: 'buyers', title: 'Buyers', description: 'What is new in the shop' }, { const: 'devs', title: 'Developers' }] },
      parts: { type: 'array', title: 'Parts', items: { anyOf: [{ const: 'api', title: 'The API' }, { const: 'ui', title: 'The pages' }] } },
      sizes: { type: 'array', items: { enum: [1, 2] } },
    },
  };

  it('show the title and what it means, one answer or several', () => {
    const [reader, parts, sizes] = questionFields(schema);
    expect([reader.type, parts.type, sizes.type]).toEqual(['enum', 'many', 'many']);
    expect(reader.options).toEqual([{ value: 'buyers', label: 'Buyers', about: 'What is new in the shop' }, { value: 'devs', label: 'Developers', about: null }]);
    expect(initialValues(schema)).toEqual({ reader: '', parts: [], sizes: [] });
  });

  it('send the value, not the title', () => {
    expect(questionContent(schema, { reader: 'devs', parts: ['ui', 'api'], sizes: ['2'] })).toEqual({ content: { reader: 'devs', parts: ['ui', 'api'], sizes: [2] } });
    expect(Object.keys((questionContent(schema, { reader: 'devs', parts: [], sizes: [] }) as { errors: object }).errors)).toEqual(['parts']);
  });
});

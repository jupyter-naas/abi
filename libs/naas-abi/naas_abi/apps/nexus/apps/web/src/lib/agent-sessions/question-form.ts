/**
 * The form of a question (an ACP elicitation in form mode): one field for each property of
 * its flat schema (string, number, integer, boolean, and an enum: one answer, or several).
 */
import { msg, translate } from '@/i18n/message';
import type { QuestionProperty, QuestionSchema } from './reducer';

export type QuestionFieldType = 'string' | 'number' | 'integer' | 'boolean' | 'enum' | 'many';

export interface QuestionField {
  name: string;
  label: string;
  description: string | null;
  type: QuestionFieldType;
  required: boolean;
  options: { value: string; label: string; about: string | null }[];
}

export type QuestionValue = string | boolean | string[];
export type QuestionValues = Record<string, QuestionValue>;

/** The answers that a property offers: plain, or each with its title. */
function choicesOf(prop: QuestionProperty): { value: string | number; label: string; about: string | null }[] {
  const titled = prop.oneOf ?? prop.items?.anyOf;
  if (Array.isArray(titled) && titled.length > 0) return titled.map((option) => ({ value: option.const, label: option.title || String(option.const), about: option.description || null }));
  const plain = prop.enum ?? prop.items?.enum;
  return Array.isArray(plain) ? plain.map((value, i) => ({ value, label: prop.enumNames?.[i] ?? String(value), about: null })) : [];
}

export function questionFields(schema: QuestionSchema | null): QuestionField[] {
  if (!schema?.properties) return [];
  const required = new Set(schema.required ?? []);
  return Object.entries(schema.properties).map(([name, prop]) => {
    const choices = choicesOf(prop);
    const type: QuestionFieldType = choices.length > 0
      ? prop.type === 'array' ? 'many' : 'enum'
      : prop.type === 'boolean' || prop.type === 'number' || prop.type === 'integer'
        ? prop.type
        : 'string';
    return {
      name,
      label: prop.title || name,
      description: prop.description ?? null,
      type,
      required: required.has(name),
      options: choices.map((choice) => ({ ...choice, value: String(choice.value) })),
    };
  });
}

export function initialValues(schema: QuestionSchema | null): QuestionValues {
  const values: QuestionValues = {};
  for (const field of questionFields(schema)) {
    const fallback = schema?.properties?.[field.name]?.default;
    if (field.type === 'boolean') values[field.name] = fallback === true;
    else if (field.type === 'many') values[field.name] = Array.isArray(fallback) ? fallback.map(String) : [];
    else values[field.name] = fallback === undefined || fallback === null ? '' : String(fallback);
  }
  return values;
}

/**
 * The answer's content from the form's values, or the errors by field. An empty optional
 * field is left out; a number is sent as a number.
 */
export function questionContent(
  schema: QuestionSchema | null,
  values: QuestionValues,
): { content: Record<string, unknown> } | { errors: Record<string, string> } {
  const content: Record<string, unknown> = {};
  const errors: Record<string, string> = {};
  for (const field of questionFields(schema)) {
    const value = values[field.name];
    if (field.type === 'boolean') {
      content[field.name] = value === true;
      continue;
    }
    const given = (text: string) => choicesOf(schema?.properties?.[field.name] ?? {}).find((choice) => String(choice.value) === text)?.value ?? text;
    if (field.type === 'many') {
      const chosen = Array.isArray(value) ? value : [];
      if (chosen.length > 0) content[field.name] = chosen.map(given);
      else if (field.required) errors[field.name] = translate(msg('common.required'));
      continue;
    }
    const text = typeof value === 'string' ? value.trim() : '';
    if (!text) {
      if (field.required) errors[field.name] = translate(msg('common.required'));
      continue;
    }
    if (field.type === 'number' || field.type === 'integer') {
      const number = Number(text);
      if (!Number.isFinite(number) || (field.type === 'integer' && !Number.isInteger(number))) {
        errors[field.name] = field.type === 'integer' ? translate(msg('agentSessions.requests.wholeNumber')) : translate(msg('agentSessions.requests.aNumber'));
        continue;
      }
      content[field.name] = number;
      continue;
    }
    if (field.type === 'enum') {
      content[field.name] = given(text);
      continue;
    }
    content[field.name] = text;
  }
  return Object.keys(errors).length > 0 ? { errors } : { content };
}

/** An answer's content in a line: "colour: red, size: 3". */
export function contentSummary(content: Record<string, unknown> | null): string {
  if (!content) return '';
  return Object.entries(content)
    .map(([key, value]) => `${key}: ${typeof value === 'string' ? value : JSON.stringify(value)}`)
    .join(', ');
}

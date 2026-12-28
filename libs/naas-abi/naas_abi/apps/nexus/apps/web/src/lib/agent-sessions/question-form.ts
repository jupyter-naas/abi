/**
 * The form of a question (an ACP elicitation in form mode): one field for each property of
 * its flat schema (string, number, integer, boolean, and an enum as a select).
 */
import { msg, translate } from '@/i18n/message';
import type { QuestionSchema } from './reducer';

export type QuestionFieldType = 'string' | 'number' | 'integer' | 'boolean' | 'enum';

export interface QuestionField {
  name: string;
  label: string;
  description: string | null;
  type: QuestionFieldType;
  required: boolean;
  options: { value: string; label: string }[];
}

export type QuestionValues = Record<string, string | boolean>;

export function questionFields(schema: QuestionSchema | null): QuestionField[] {
  if (!schema?.properties) return [];
  const required = new Set(schema.required ?? []);
  return Object.entries(schema.properties).map(([name, prop]) => {
    const isEnum = Array.isArray(prop.enum) && prop.enum.length > 0;
    const type: QuestionFieldType = isEnum
      ? 'enum'
      : prop.type === 'boolean' || prop.type === 'number' || prop.type === 'integer'
        ? prop.type
        : 'string';
    return {
      name,
      label: prop.title || name,
      description: prop.description ?? null,
      type,
      required: required.has(name),
      options: isEnum
        ? prop.enum!.map((value, i) => ({ value: String(value), label: prop.enumNames?.[i] ?? String(value) }))
        : [],
    };
  });
}

export function initialValues(schema: QuestionSchema | null): QuestionValues {
  const values: QuestionValues = {};
  for (const field of questionFields(schema)) {
    const fallback = schema?.properties?.[field.name]?.default;
    if (field.type === 'boolean') values[field.name] = fallback === true;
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
      const enumValues = schema?.properties?.[field.name]?.enum ?? [];
      const match = enumValues.find((v) => String(v) === text);
      content[field.name] = match ?? text;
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

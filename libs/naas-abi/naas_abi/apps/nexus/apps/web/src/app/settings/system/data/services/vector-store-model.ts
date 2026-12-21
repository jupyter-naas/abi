/** Pure helpers for the vector store view (no React). */
import type { Text } from '@/i18n/message';
import { dm } from '../data-text';

/** ``attributes.sample`` ("0.1,0.2,...") as numbers; empty when absent or bad. */
export function parseSample(raw: string | undefined): number[] {
  if (!raw) return [];
  const values = raw.split(',').map((v) => Number(v));
  return values.every((v) => Number.isFinite(v)) ? values : [];
}

const TEXT_FIELDS = [
  'title',
  'name',
  'text',
  'content',
  'page_content',
  'chunk',
  'document',
  'description',
  'label',
  'source',
];

/** The field a vector most likely embeds (``{field, text}``), from its metadata. */
export function textExcerpt(metadata: unknown): { field: string; text: string } | null {
  if (!metadata || typeof metadata !== 'object' || Array.isArray(metadata)) return null;
  for (const field of TEXT_FIELDS) {
    const value = (metadata as Record<string, unknown>)[field];
    if (typeof value === 'string' && value.trim()) return { field, text: value.trim() };
  }
  return null;
}

// "payload": an older download's nested payload, which the server merges into the metadata.
const FIELDS = new Set(['vector', 'metadata', 'payload', 'distance_metric']);
const METRICS = ['cosine', 'euclidean', 'l2', 'dot', 'l1'];

/** An error to show, or ``null`` when ``text`` is a writable vector document. */
export function validateVectorDocument(text: string): Text | null {
  let body: unknown;
  try {
    body = JSON.parse(text);
  } catch (error) {
    return dm('services.document.validation.notJson', { error: error instanceof Error ? error.message : String(error) });
  }
  if (!body || typeof body !== 'object' || Array.isArray(body)) {
    return dm('services.vectorStore.validation.notObject', { example: '{"vector": [...], "metadata": {...}}' });
  }
  const value = body as Record<string, unknown>;
  const unknown = Object.keys(value).filter((k) => !FIELDS.has(k));
  if (unknown.length) return dm('services.vectorStore.validation.unknownFields', { fields: unknown.join(', ') });
  if ('vector' in value) {
    const vector = value.vector;
    if (!Array.isArray(vector) || vector.length === 0) return dm('services.vectorStore.validation.emptyVector');
    const bad = vector.findIndex((v) => typeof v !== 'number' || !Number.isFinite(v));
    if (bad >= 0) return dm('services.vectorStore.validation.notNumber', { index: bad });
  }
  for (const key of ['metadata', 'payload']) {
    const v = value[key];
    if (v !== undefined && v !== null && (typeof v !== 'object' || Array.isArray(v))) {
      return dm('services.vectorStore.validation.notJsonObject', { key });
    }
  }
  if (value.distance_metric !== undefined && !METRICS.includes(String(value.distance_metric))) {
    return dm('services.vectorStore.validation.metric', { metrics: METRICS.join(', ') });
  }
  return null;
}

export const VECTOR_TEMPLATE = '{\n  "vector": [],\n  "metadata": {\n    "text": ""\n  }\n}\n';

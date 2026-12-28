// Vertical registry.
//
// A "vertical" is a locked-down, composable view over the horizontal coding
// primitives (coding environment + agents + source control) targeting one abi
// module's surface, so less-technical users can leverage them for a specific
// use case. New verticals are added here (config) + a view that composes the
// shared primitives — no backend changes.

/** A vertical; its title and description are `verticals.items.<id>`. */
export interface VerticalDef {
  id: VerticalId;
  module: string;
  agent: string;
}

export type VerticalId = 'data-pipeline' | 'ontology-editor';

export const VERTICALS: VerticalDef[] = [
  { id: 'data-pipeline', module: 'pipelines', agent: 'aia' },
  { id: 'ontology-editor', module: 'ontology', agent: 'aia' },
];

export function getVertical(id: string): VerticalDef | undefined {
  return VERTICALS.find((v) => v.id === id);
}

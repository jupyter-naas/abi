import { describe, expect, it } from 'vitest';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { OntologyFilePicker, ontologyFileOption } from './ontology-file-picker';

const artifact = { path: '/m/cco/ArtifactOntology.ttl', name: 'Artifact Ontology', moduleName: 'cco' };

describe('the ontology search', () => {
  it('names the ontology, with the module and the file under it', () => {
    expect(ontologyFileOption(artifact)).toMatchObject({
      value: artifact.path,
      label: 'Artifact Ontology',
      detail: 'cco · ArtifactOntology.ttl',
    });
  });

  it('shows the ontology name on the closed picker', () => {
    const html = renderToStaticMarkup(createElement(OntologyFilePicker, {
      files: [artifact], value: [artifact.path], onToggle: () => {}, onClear: () => {}, loading: false, error: null,
    }));
    expect(html).toContain('Artifact Ontology');
    expect(html).not.toContain('ArtifactOntology.ttl');
  });
});

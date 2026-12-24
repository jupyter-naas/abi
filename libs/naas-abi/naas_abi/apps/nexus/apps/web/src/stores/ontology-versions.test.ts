import { beforeEach, describe, expect, it } from 'vitest';
import { changedSince, useOntologyVersions } from './ontology-versions';

const ZOO = 'https://example.org/ontologies/ws-1/zoo';
const FARM = 'https://example.org/ontologies/ws-1/farm';

const state = () => useOntologyVersions.getState();
const changed = (ontology: string) => changedSince(state(), ontology);

describe('ontology versions seen in this browser', () => {
  beforeEach(() => useOntologyVersions.setState({ seen: {}, latest: {}, open: null }));

  it('marks nothing on the first follow', () => {
    state().followed({ [ZOO]: 4, [FARM]: 1 });
    expect(changed(ZOO)).toBe(false);
    expect(changed(FARM)).toBe(false);
  });

  it('marks an ontology someone else saved, until it is opened', () => {
    state().followed({ [ZOO]: 4 });
    state().heard({ ontology: ZOO, version: 5, author_id: 'alice' }, 'bob');
    expect(changed(ZOO)).toBe(true);
    state().opened(ZOO);
    expect(changed(ZOO)).toBe(false);
  });

  it('never marks what the person saved, nor the ontology open', () => {
    state().followed({ [ZOO]: 4, [FARM]: 2 });
    state().heard({ ontology: ZOO, version: 5, author_id: 'bob' }, 'bob');
    state().opened(FARM);
    state().heard({ ontology: FARM, version: 3, author_id: 'alice' }, 'bob');
    expect(changed(ZOO)).toBe(false);
    expect(changed(FARM)).toBe(false);
  });

  it('marks what changed while the page was away', () => {
    state().followed({ [ZOO]: 4 });
    useOntologyVersions.setState({ latest: {} });
    state().followed({ [ZOO]: 6 });
    expect(changed(ZOO)).toBe(true);
  });

  it('marks a version of an ontology first heard of', () => {
    state().heard({ ontology: ZOO, version: 2, author_id: 'alice' }, 'bob');
    expect(changed(ZOO)).toBe(true);
  });

  it('ignores an event without an ontology or a number', () => {
    state().heard({ ontology: ZOO }, 'bob');
    state().heard({ version: 3 }, 'bob');
    expect(state().latest).toEqual({});
  });
});

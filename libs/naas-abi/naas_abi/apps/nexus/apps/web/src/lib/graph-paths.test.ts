import { describe, expect, it } from 'vitest';
import { canSearch, emptyPathsOptions, pathEdges, pathLayout, pathsBody, relationTaken, type FoundPath } from './graph-paths';

const ends = { source: { uri: 'urn:a' }, target: { uri: 'urn:z' } };
const triple = (source: string, target: string, label: string) => ({ source, target, predicate: `urn:${label}`, label });

describe('path options', () => {
  it('asks for two different ends', () => {
    expect(canSearch(emptyPathsOptions())).toBe(false);
    expect(canSearch({ ...emptyPathsOptions(), ...ends })).toBe(true);
    expect(canSearch({ ...emptyPathsOptions(), ...ends, target: ends.source })).toBe(false);
  });

  it('sends what was unticked as excluded, and what was ticked after "Deselect all" as the only ones', () => {
    const options = { ...emptyPathsOptions(), ...ends };
    const except = { ...options, relations: { only: false, uris: ['urn:in'] } };
    expect(pathsBody(except)).toMatchObject({ source_uri: 'urn:a', target_uri: 'urn:z', max_depth: 3, predicates: [], excluded_predicates: ['urn:in'], hub_limit: 200 });
    expect([relationTaken(except, 'urn:in'), relationTaken(except, 'urn:owns')]).toEqual([false, true]);
    const only = { ...options, skipHubs: false, relations: { only: true, uris: ['urn:in'] } };
    expect(pathsBody(only)).toMatchObject({ predicates: ['urn:in'], excluded_predicates: [], hub_limit: 0 });
    expect([relationTaken(only, 'urn:in'), relationTaken(only, 'urn:owns')]).toEqual([true, false]);
    expect(canSearch({ ...options, relations: { only: true, uris: [] } })).toBe(false);
  });
});

describe('paths as a graph', () => {
  const paths: FoundPath[] = [
    { nodes: ['a', 'z'], hops: [[triple('a', 'z', 'owns'), triple('z', 'a', 'hired')]] },
    { nodes: ['a', 'b', 'z'], hops: [[triple('a', 'b', 'knows')], [triple('z', 'b', 'employs')]] },
  ];

  it('draws one edge per linked pair, without an arrow when triples go both ways', () => {
    expect(pathEdges(paths)).toEqual([
      { id: 'a|z', source: 'a', target: 'z', label: 'owns, hired', directed: false },
      { id: 'a|b', source: 'a', target: 'b', label: 'knows', directed: true },
      { id: 'b|z', source: 'z', target: 'b', label: 'employs', directed: true },
    ]);
  });

  const through = (...middle: string[]): FoundPath => ({ nodes: ['a', ...middle, 'z'], hops: [] });

  it('goes down from the source to the target for a few paths, with no two cards on each other', () => {
    const at = pathLayout([...paths, through('c')]);
    expect(at.a.y).toBeLessThan(at.b.y);
    expect(at.b.y).toBeLessThan(at.z.y);
    expect(Math.abs(at.b.x - at.c.x)).toBeGreaterThanOrEqual(200);
    expect(pathLayout([])).toEqual({});
  });

  it('goes across for many paths', () => {
    const at = pathLayout(Array.from({ length: 10 }, (_, index) => through(`m${index}`)));
    expect(at.a.x).toBeLessThan(at.m0.x);
    expect(at.m0.x).toBeLessThan(at.z.x);
    expect(Math.abs(at.m0.y - at.m1.y)).toBeGreaterThanOrEqual(66);
  });
});

import { msg } from '@/i18n/message';
import assert from 'node:assert/strict';
import { test } from 'vitest';
import {classTerms,explorerQuery,explorerRequest,explorerScope,explorerScopeHasMultipleGraphs,explorerShowsGraphHint,graphMode,groupComposerViews,groupSearchHitsByClass,instanceGraphsHint,mergeInstanceHits,openGraphResource,toggleValue,graphModule} from './graph-explorer';
test('an instance in several graphs is one row, its graphs counted', () => {
  const rows = mergeInstanceHits([
    {uri:'urn:Acme',label:'Acme',graph_uri:'urn:g1'},
    {uri:'urn:Bob',label:'Bob',graph_uri:'urn:g1'},
    {uri:'urn:Acme',label:'Acme',graph_uri:'urn:g2'},
    {uri:'urn:Acme',label:'Acme',graph_uri:'urn:g2'},
  ]);
  assert.deepEqual(rows.map((row) => [row.uri, row.graph_uri, row.graph_uris]), [['urn:Acme','urn:g1',['urn:g1','urn:g2']], ['urn:Bob','urn:g1',['urn:g1']]]);
  assert.deepEqual(instanceGraphsHint(['urn:g1','urn:g2'], {'urn:g1':'Sales'}), {text:msg('common.graphCount',{count:2}), title:'Sales\nurn:g2'});
  assert.deepEqual(instanceGraphsHint(['urn:g1'], {'urn:g1':'Sales'}), {text:'Sales', title:'Sales'});
  const groups = groupSearchHitsByClass([
    {uri:'urn:Acme',label:'Acme',kind:'individual',class_uri:'urn:Org',class_label:'Org',graph_uri:'urn:g1',instance_count:0},
    {uri:'urn:Acme',label:'Acme',kind:'individual',class_uri:'urn:Org',class_label:'Org',graph_uri:'urn:g2',instance_count:0},
  ]);
  assert.equal(groups[0].instances.length, 1);
  assert.deepEqual(groups[0].instances[0].graph_uris, ['urn:g1','urn:g2']);
});
import {buildDictionaryTree} from './ontology-dictionary-tree';

test('Explorer defaults to dashboard and supports direct instance links', () => {
  assert.equal(explorerScope('').dashboard,true);
  assert.equal(explorerScope('class=urn%3APerson').dashboard,false);
  assert.equal(explorerScope('view=instances').dashboard,false);
});
test('URI filters accumulate, deduplicate and preserve layout', () => {
  const query = explorerQuery('list=hierarchy&graph=urn%3Aa&class=urn%3APerson',{graph:['urn:a','urn:b'],class:null});
  assert.deepEqual(explorerScope(query),{graphs:['urn:a','urn:b'],classes:[],activeClass:'',hierarchy:true,bfo:false,dashboard:true});
  assert.equal(explorerScope('list=bfo').bfo, true);
  assert.equal(explorerScope('list=bfo').hierarchy, false);
  assert.deepEqual(toggleValue(['a','b'],'a'),['b']);
  assert.deepEqual(toggleValue(['a'],'b'),['a','b']);
  assert.deepEqual(explorerScope('graph=a&graph=a').graphs,['a']);
});
test('class filters and canvas selection stay distinct, dashboard clears both explicitly', () => {
  const query = 'classFilter=urn%3AA&classFilter=urn%3AB&class=urn%3AA&view=instances&graph=urn%3Ag';
  assert.deepEqual(explorerScope(query).classes,['urn:A','urn:B']);
  const dashboard = explorerScope(explorerQuery(query,{classFilter:null,class:null,view:null}));
  assert.equal(dashboard.dashboard,true);assert.deepEqual(dashboard.graphs,['urn:g']);
});
test('Composer and legacy URLs use the same saved-view sidebar', () => {
  for (const view of ['composer','explore-next','explore']) assert.equal(graphMode(`/workspace/ws/graph/${view}`),'composer');
  assert.equal(graphMode('/workspace/ws/graph/explorer'),'explorer');
});
test('the graph the page has open rides into the Knowledge Graph agent pane', () => {
  assert.deepEqual(openGraphResource('graph=urn%3Ag1&view=instances'), {feature:'graph',kind:'graph',id:'urn:g1'});
  assert.equal(openGraphResource(''), null);
  assert.equal(openGraphResource('graph=urn%3Ag1&graph=urn%3Ag2'), null);
  assert.deepEqual(openGraphResource('graph=urn%3Ag1&graph=urn%3Ag2&view=individual&selected=urn%3Ax&selectedGraph=urn%3Ag2'), {feature:'graph',kind:'graph',id:'urn:g2'});
});
test('saved views retain paths, IDs and sort order without mutating their source', () => {
  const source=[{id:'2',path:'Team/Finance',name:null,label:'Z'},{id:'1',path:'Team/Finance',name:'A',label:'fallback'},{id:'0',path:'',label:'Root'}];
  const result=groupComposerViews(source);
  assert.equal(result[0].path,'');assert.deepEqual(result[1].views.map(v=>v.id),['1','2']);
  assert.deepEqual(source.map(v=>v.id),['2','1','0']);
});
test('hierarchy preserves URI identity and survives cycles and duplicate class names', () => {
  const terms=classTerms([{uri:'a',label:'Person',count:2,parents:['b']},{uri:'b',label:'Person',count:3,parents:['a']}]);
  const tree=buildDictionaryTree(terms);assert.equal(tree.length,1);assert.equal(tree[0].children.length,1);
  assert.notEqual(tree[0].id,tree[0].children[0].id);
});


test('Search hits nest named instances under their rdf:type class', () => {
  const groups = groupSearchHitsByClass([
    {uri:'urn:Person',label:'Person',kind:'class',class_uri:'urn:Person',class_label:'Person',graph_uri:'urn:g',instance_count:3},
    {uri:'urn:Alice',label:'Alice',kind:'individual',class_uri:'urn:Person',class_label:'Person',graph_uri:'urn:g',instance_count:0},
    {uri:'urn:Carol',label:'Carol',kind:'individual',class_uri:'urn:Person',class_label:'Person',graph_uri:'urn:g',instance_count:0},
    {uri:'urn:Acme',label:'Acme',kind:'individual',class_uri:'urn:Org',class_label:'Organization',graph_uri:'urn:g',instance_count:0},
  ]);
  assert.deepEqual(groups.map(g => g.class_label), ['Organization', 'Person']);
  assert.deepEqual(groups[1].instances.map(item => item.label), ['Alice', 'Carol']);
  assert.equal(groups[1].instance_count, 3);
  assert.deepEqual(groups[0].instances.map(item => item.label), ['Acme']);
});
test('A class-only search hit stays a parent with no children so the list can load members', () => {
  const groups = groupSearchHitsByClass([
    {uri:'urn:Person',label:'Person',kind:'class',class_uri:'urn:Person',class_label:'Person',graph_uri:'urn:g',instance_count:6},
  ]);
  assert.equal(groups.length, 1);
  assert.equal(groups[0].class_uri, 'urn:Person');
  assert.deepEqual(groups[0].instances, []);
  assert.equal(groups[0].instance_count, 6);
});

test('Graph hints stay off for one selected graph or one visible graph', () => {
  assert.equal(explorerScopeHasMultipleGraphs(['urn:alpha'], 4), false);
  assert.equal(explorerScopeHasMultipleGraphs([], 1), false);
  assert.equal(explorerScopeHasMultipleGraphs([], 4), true);
  assert.equal(explorerScopeHasMultipleGraphs(['urn:a', 'urn:b'], 2), true);
  assert.equal(explorerShowsGraphHint([], 4, ['urn:alpha', 'urn:alpha']), false);
  assert.equal(explorerShowsGraphHint([], 4, ['urn:alpha', 'urn:other']), true);
  assert.equal(explorerShowsGraphHint(['urn:alpha'], 4, ['urn:alpha', 'urn:other']), false);
});

test('a graph\'s page keeps the graph and class selection; old Network and Details links land on it', () => {
  const query = 'graph=urn%3AA&graph=urn%3AB&class=urn%3APerson&classFilter=urn%3APerson&list=hierarchy';
  for (const view of ['instances', 'network', 'details']) {
    const scope = explorerScope(explorerQuery(query, { view }));
    assert.equal('view' in scope, false);
    assert.equal(scope.dashboard, false);
    assert.deepEqual(scope.graphs, ['urn:A', 'urn:B']);
    assert.equal(scope.activeClass, 'urn:Person');
    assert.deepEqual(scope.classes, ['urn:Person']);
    assert.equal(scope.hierarchy, true);
  }
  assert.equal(explorerScope('view=network').dashboard, false);
  assert.equal(explorerScope('view=details').dashboard, false);
  assert.equal(explorerScope('view=unrecognized').dashboard, true);
});

test('a workspace and an organization read their own Explorer routes, the platform the admin ones', () => {
  assert.deepEqual(explorerRequest({ scope: 'workspace', workspaceId: 'ws-1' }, 'overview', { graph_uris: ['urn:g'] }), {
    endpoint: 'explorer/overview',
    body: { workspace_id: 'ws-1', graph_uris: ['urn:g'] },
  });
  assert.deepEqual(explorerRequest({ scope: 'platform' }, 'instances', { graph_uris: [], limit: 50 }), {
    endpoint: 'admin/explorer/instances',
    body: { graph_uris: [], limit: 50 },
  });
  assert.deepEqual(explorerRequest({ scope: 'organization', orgId: 'org 1' }, 'catalog', { graph_uris: [] }), {
    endpoint: 'organizations/org%201/explorer/catalog',
    body: { graph_uris: [] },
  });
});

test('A graph says where it comes from by its IRI', () => {
  assert.equal(graphModule('http://ontology.naas.ai/graph/people/example'), 'people');
  assert.equal(graphModule('http://ontology.naas.ai/graph/ws-020b55a7b116/market', 'Core Team'), 'Core Team · ws-020b55a7b116');
  assert.equal(graphModule('http://ontology.naas.ai/graph/ws-020b55a7b116/market'), 'ws-020b55a7b116');
  assert.equal(graphModule('http://ontology.naas.ai/graph/alstom'), null);
  assert.equal(graphModule('urn:graph:alpha'), null);
});

import { test } from 'vitest';
import assert from 'node:assert/strict';
import { createTranslator } from 'next-intl';
import en from '../../messages/en.json';
import fr from '../../messages/fr.json';
import { formatter } from '@/i18n/format';
import {
  formatPeriod, initials, readSearchRoute, resolveScope, safeImage, searchHref,
} from './search-topics';

test('a search view round-trips through its URL', () => {
  const href = searchHref('ws 1', { scope: 'person', q: 'alice', item: 'http://x/a#b', tab: 'ontology' });
  assert.equal(href.split('?')[0], '/workspace/ws%201/search');
  assert.deepEqual(readSearchRoute(new URLSearchParams(href.split('?')[1])), {
    scope: 'person', q: 'alice', item: 'http://x/a#b', tab: 'ontology',
  });
  assert.equal(searchHref('w', {}), '/workspace/w/search');
  assert.equal(searchHref('w', { scope: 'all', q: 'x' }), '/workspace/w/search?q=x');
});

test('an opened individual lands on the detail tab and keeps it across tabs', () => {
  const href = searchHref('ws', { scope: 'person', item: 'http://x/alice', tab: 'details' });
  assert.match(href, /tab=details/);
  const route = readSearchRoute(new URLSearchParams(href.split('?')[1]));
  assert.equal(route.tab, 'details');
  const ontology = readSearchRoute(new URLSearchParams(searchHref('ws', { ...route, tab: 'ontology' }).split('?')[1]));
  assert.equal(ontology.item, 'http://x/alice');
  assert.equal(readSearchRoute(new URLSearchParams('tab=nope')).tab, 'results');
});

test('the earlier ?topic= links still open their topic', () => {
  assert.equal(readSearchRoute(new URLSearchParams('topic=person')).scope, 'person');
});

test('an unknown scope falls back to the All view', () => {
  const scopes = [{ id: 'person' }, { id: 'files' }];
  assert.equal(resolveScope(scopes, 'files'), 'files');
  assert.equal(resolveScope(scopes, 'nope'), null);
  assert.equal(resolveScope(scopes, null), null);
});

test('only loadable images are rendered', () => {
  assert.equal(safeImage('https://cdn/x.png'), 'https://cdn/x.png');
  assert.equal(safeImage('assets/portraits/a.svg'), null);
  assert.equal(safeImage('javascript:alert(1)'), null);
  assert.equal(safeImage(null), null);
  assert.equal(safeImage('/api/app/portraits/a.jpeg'), '/api/app/portraits/a.jpeg');
  assert.equal(safeImage('/api/app/portraits/a.jpeg', 'https://api.localhost/'), 'https://api.localhost/api/app/portraits/a.jpeg');
  assert.equal(safeImage('/static/a.png', 'https://api.localhost'), '/static/a.png');
});

test('periods and initials', () => {
  const t = createTranslator({ locale: 'en', messages: en, namespace: 'search.period' });
  const format = formatter('en');
  assert.equal(formatPeriod('2019-10-01', null, format, t), 'Oct 2019 – present');
  assert.equal(formatPeriod('2019-10-01', '2022-12-31', format, t), 'Oct 2019 – Dec 2022');
  assert.equal(formatPeriod(null, '2022-12-31', format, t), 'until Dec 2022');
  assert.equal(formatPeriod(null, null, format, t), null);
  const tFr = createTranslator({ locale: 'fr', messages: fr, namespace: 'search.period' });
  assert.equal(formatPeriod('2019-10-01', null, formatter('fr'), tFr), 'oct. 2019 – aujourd’hui');
  assert.equal(initials('Alice  Dupont'), 'AD');
  assert.equal(initials(''), '?');
});

import { describe, it } from 'vitest';
import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { findRepoRoot, resolveLocalImageFile } from './local-image-file';

describe('resolveLocalImageFile', () => {
  const root = mkdtempSync(path.join(tmpdir(), 'nexus-image-'));
  mkdirSync(path.join(root, 'src', 'mod', 'assets'), { recursive: true });
  const rel = path.join('src', 'mod', 'assets', 'portrait.png');
  const abs = path.join(root, rel);
  writeFileSync(abs, 'png');
  for (const dir of [
    ['storage', 'datastore', 'ws1'],
    ['storage', 'datastore', 'assets'],
    ['Storage', 'datastore', 'assets'],
    ['STORAGE', 'datastore', 'assets'],
    ['src', 'mod', '.Git', 'assets'],
    ['src', 'mod', 'data'],
    ['src', 'mod', 'public'],
  ]) {
    mkdirSync(path.join(root, ...dir), { recursive: true });
    writeFileSync(path.join(root, ...dir, 'x.png'), 'png');
  }

  it('resolves repo-relative image paths in an asset directory', () => {
    assert.equal(resolveLocalImageFile('src/mod/assets/portrait.png', root), abs);
    assert.equal(
      resolveLocalImageFile('src/mod/public/x.png', root),
      path.join(root, 'src', 'mod', 'public', 'x.png'),
    );
  });

  it('reads nothing outside the asset directories (#904, G7)', () => {
    // The object store of `abi dev` holds every workspace's files: never through this route.
    assert.equal(resolveLocalImageFile('storage/datastore/ws1/x.png', root), null);
    assert.equal(resolveLocalImageFile('storage/datastore/assets/x.png', root), null);
    assert.equal(resolveLocalImageFile('src/mod/data/x.png', root), null);
    // A case-insensitive file system (macOS) opens Storage/ as storage/: no case gets past.
    assert.equal(resolveLocalImageFile('Storage/datastore/assets/x.png', root), null);
    assert.equal(resolveLocalImageFile('STORAGE/datastore/assets/x.png', root), null);
    assert.equal(resolveLocalImageFile('src/mod/.Git/assets/x.png', root), null);
    assert.equal(
      resolveLocalImageFile(pathToFileURL(path.join(root, 'storage', 'datastore', 'ws1', 'x.png')).href, root),
      null,
    );
  });

  it('resolves file URIs that sit under the repo', () => {
    assert.equal(resolveLocalImageFile(pathToFileURL(abs).href, root), abs);
  });

  it('rejects path escape and non-images', () => {
    assert.equal(resolveLocalImageFile('../secret.png', root), null);
    assert.equal(resolveLocalImageFile('src/mod/notes.txt', root), null);
    assert.equal(resolveLocalImageFile('file:///etc/hosts', root), null);
  });
});

describe('findRepoRoot', () => {
  it('skips a nested git checkout and uses the tree that has src/', () => {
    const outer = mkdtempSync(path.join(tmpdir(), 'nexus-repo-'));
    mkdirSync(path.join(outer, 'src'), { recursive: true });
    writeFileSync(path.join(outer, 'AGENTS.md'), 'root');
    writeFileSync(path.join(outer, '.git'), 'outer');
    const nested = path.join(outer, 'engine', 'apps', 'web');
    mkdirSync(nested, { recursive: true });
    writeFileSync(path.join(outer, 'engine', '.git'), 'nested');
    writeFileSync(path.join(outer, 'engine', 'AGENTS.md'), 'engine');
    assert.equal(findRepoRoot(nested), outer);
  });
});

import { existsSync, readFileSync, realpathSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const IMAGE_EXT = new Set(['.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.avif', '.bmp', '.ico']);

const MIME: Record<string, string> = {
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.svg': 'image/svg+xml',
  '.avif': 'image/avif',
  '.bmp': 'image/bmp',
  '.ico': 'image/x-icon',
};

/**
 * Walk up from the web app. Nested checkouts (engine submodule) have .git first;
 * prefer the outermost tree that actually contains src/ so module portraits resolve.
 */
export function findRepoRoot(start = process.cwd()): string | null {
  const candidates: string[] = [];
  let dir = path.resolve(start);
  for (let i = 0; i < 16; i++) {
    const hasGit = existsSync(path.join(dir, '.git'));
    const hasSrcHandbook = existsSync(path.join(dir, 'src')) && existsSync(path.join(dir, 'AGENTS.md'));
    if (hasGit || hasSrcHandbook) candidates.push(dir);
    const parent = path.dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  for (let i = candidates.length - 1; i >= 0; i--) {
    if (existsSync(path.join(candidates[i], 'src'))) return candidates[i];
  }
  return candidates[0] || process.env.ABI_REPO_ROOT?.trim() || null;
}

function underRoot(resolved: string, repoRoot: string): boolean {
  const root = path.resolve(repoRoot);
  const prefix = root.endsWith(path.sep) ? root : root + path.sep;
  return resolved === root || resolved.startsWith(prefix);
}

/** The folders a module ships its images in: `<module>/assets/...` and `<app>/public/...`. */
const ASSET_DIRS = new Set(['assets', 'public']);

/** Top-level folders of a project that hold its data, never served whatever their sub-folders are called. */
const DATA_ROOTS = new Set(['storage', 'node_modules']);

/**
 * Whether a file under the repository is a shipped asset: one of its folders is an
 * asset folder, and it is not under the project's data (`storage/`: the object store
 * of `abi dev`, every workspace's files) or a hidden folder. Anything else would let
 * any signed-in user read other workspaces' images past IAM (#904, G7).
 */
function isAssetPath(resolved: string, repoRoot: string): boolean {
  // Lower-cased: a case-insensitive file system (macOS) opens `Storage/` as `storage/`.
  const parts = path.relative(path.resolve(repoRoot), resolved).toLowerCase().split(path.sep);
  const dirs = parts.slice(0, -1);
  if (!dirs.length || DATA_ROOTS.has(dirs[0])) return false;
  if (dirs.some(dir => dir.startsWith('.'))) return false;
  return dirs.some(dir => ASSET_DIRS.has(dir));
}

/**
 * Resolve a file:// URI or repo-relative image path to a shipped image under the repo.
 * Rejects absolute paths outside the repo, files outside the asset folders and
 * non-image suffixes.
 */
export function resolveLocalImageFile(url: string, repoRoot = findRepoRoot()): string | null {
  const trimmed = url.trim();
  if (!trimmed || !repoRoot) return null;

  let candidate: string | null = null;
  if (trimmed.startsWith('file://')) {
    try {
      candidate = fileURLToPath(trimmed);
    } catch {
      return null;
    }
  } else if (!trimmed.includes('://') && !path.isAbsolute(trimmed)) {
    const rel = trimmed.replace(/^\/+/, '');
    if (!rel || rel.split(/[\\/]/).includes('..')) return null;
    candidate = path.join(repoRoot, rel);
  } else {
    return null;
  }

  const resolved = path.resolve(candidate);
  if (!underRoot(resolved, repoRoot)) return null;
  if (!isAssetPath(resolved, repoRoot)) return null;
  if (!IMAGE_EXT.has(path.extname(resolved).toLowerCase())) return null;
  if (!existsSync(resolved)) return null;
  // A link inside an asset folder must not lead out of one.
  // `.native` gives the case the file system stores, not the case asked for.
  const real = realpathSync.native(resolved);
  const realRoot = realpathSync.native(repoRoot);
  if (!underRoot(real, realRoot) || !isAssetPath(real, realRoot)) return null;
  return resolved;
}

export function readLocalImage(url: string): { bytes: Buffer; contentType: string } | null {
  const file = resolveLocalImageFile(url);
  if (!file) return null;
  return {
    bytes: readFileSync(file),
    contentType: MIME[path.extname(file).toLowerCase()] || 'application/octet-stream',
  };
}

// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {createHash} from 'node:crypto';
import {existsSync, readdirSync, readFileSync} from 'node:fs';
import {join, relative, resolve, sep} from 'node:path';
import {defineConfig, type Plugin, searchForWorkspaceRoot} from 'vite';

import {getGitCommitHash, injectGitRevisionIntoHtml, isHeadCommitPublished, REPO_ROOT, verifyGitStatusForBuild,} from './scripts/check_git_status.mjs';

const POPUP_ALLOWED_PREFIXES = [
  '/auth',
  '/privacy',
];

const VIRTUAL_MODULE_ID = 'virtual:crossbench-files';

// Files next to the WebPageReplay sources that Crossbench needs at run time:
// it pushes the keys and the script to the device together with `wpr`, and
// it recognises the directory by `deterministic.js`.
const WPR_DIR = 'third_party/webpagereplay';
const WPR_SUPPORT_FILES = [
  'deterministic.js',
  'ecdsa_cert.pem',
  'ecdsa_key.pem',
  'wpr_cert.pem',
  'wpr_key.pem',
  'wpr_public_hash.txt',
];
const RESOLVED_VIRTUAL_MODULE_ID = '\0' + VIRTUAL_MODULE_ID;

/**
 * Returns the WPR support files, keyed by their path in the virtual file
 * system. Throws if `required` and one is missing, because benchmarks that
 * replay recorded pages cannot run without them.
 */
function collectWprSupportFiles(
    repoRoot: string, required: boolean): Record<string, string> {
  const files: Record<string, string> = {};
  for (const name of WPR_SUPPORT_FILES) {
    const full = join(repoRoot, WPR_DIR, name);
    if (existsSync(full)) {
      files[`/${WPR_DIR}/${name}`] = readFileSync(full, 'utf-8');
    } else if (required) {
      throw new Error(
          `Missing ${full}. Run \`gclient sync\` so that ` +
          'third_party/webpagereplay is checked out.');
    }
  }
  return files;
}

function collectCrossbenchFilesFromRepo(
    repoRoot: string, requireWprFiles: boolean): Record<string, string> {
  const files: Record<string, string> = {};
  const skipDirs = new Set(['__pycache__', 'node_modules', 'dist', '.git']);

  const scanDir = (dirPath: string, prefix: string) => {
    if (!existsSync(dirPath)) {
      return;
    }
    const entries = readdirSync(dirPath, {withFileTypes: true});
    for (const entry of entries) {
      if (entry.name.startsWith('.')) {
        continue;
      }
      const fullPath = join(dirPath, entry.name);
      if (entry.isDirectory()) {
        if (!skipDirs.has(entry.name)) {
          scanDir(fullPath, prefix);
        }
      } else if (entry.isFile()) {
        // Only bundle text/config/source files needed by Crossbench in Pyodide;
        // skip binary PNG/SVG/PB test assets to keep the bundle compact.
        if (/\.(?:png|jpg|jpeg|gif|webp|ico|svg|pb|gz|zip|tar|wasm)$/i.test(
                entry.name)) {
          continue;
        }
        const rel =
            relative(join(repoRoot, prefix), fullPath).split(sep).join('/');
        files[`/${prefix}/${rel}`] = readFileSync(fullPath, 'utf-8');
      }
    }
  };

  scanDir(join(repoRoot, 'crossbench'), 'crossbench');
  scanDir(join(repoRoot, 'config'), 'config');
  scanDir(join(repoRoot, 'third_party/protoc'), 'third_party/protoc');
  scanDir(join(repoRoot, 'tools/protoc'), 'tools/protoc');

  Object.assign(files, collectWprSupportFiles(repoRoot, requireWprFiles));

  for (const initRel of ['third_party/__init__.py', 'tools/__init__.py']) {
    const full = join(repoRoot, initRel);
    if (existsSync(full)) {
      files['/' + initRel] = readFileSync(full, 'utf-8');
    }
  }

  return files;
}

/**
 * Bundles all Crossbench Python & config files into a single lazy virtual
 * module instead of ~1,870 individual `import.meta.glob` HTTP requests in dev.
 */
function crossbenchVirtualFilesPlugin(requireWprFiles: boolean): Plugin {
  let cachedCode: string|null = null;

  return {
    name: 'crossbench-virtual-files-plugin',
    resolveId(id) {
      if (id === VIRTUAL_MODULE_ID) {
        return RESOLVED_VIRTUAL_MODULE_ID;
      }
      return null;
    },
    load(id) {
      if (id !== RESOLVED_VIRTUAL_MODULE_ID) {
        return null;
      }
      if (!cachedCode) {
        const filesMap =
            collectCrossbenchFilesFromRepo(REPO_ROOT, requireWprFiles);
        cachedCode = `export default ${JSON.stringify(filesMap)};`;
      }
      return cachedCode;
    },
    handleHotUpdate({file}) {
      if (file.includes(`${sep}crossbench${sep}`) ||
          file.includes(`${sep}config${sep}`)) {
        cachedCode = null;
      }
    },
  };
}

/**
 * Maps every file under `public/bin` to a short content hash. The app appends
 * it to the URL, which lets those files be cached immutably (`firebase.json`).
 */
function collectBinAssetVersions(binDir: string): Record<string, string> {
  const versions: Record<string, string> = {};
  if (!existsSync(binDir)) {
    return versions;
  }
  const entries = readdirSync(binDir, {withFileTypes: true, recursive: true});
  for (const entry of entries) {
    if (!entry.isFile()) {
      continue;
    }
    const fullPath = join(entry.parentPath, entry.name);
    const urlPath = '/bin/' + relative(binDir, fullPath).split(sep).join('/');
    const digest = createHash('sha256').update(readFileSync(fullPath));
    versions[urlPath] = digest.digest('hex').slice(0, 16);
  }
  return versions;
}

function securityHeadersPlugin(): Plugin {
  const handler = (req: any, res: any, next: any) => {
    const url = String(req.url || '');
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('X-Frame-Options', 'DENY');
    res.setHeader(
        'Permissions-Policy', 'camera=(), microphone=(), geolocation=()');
    if (POPUP_ALLOWED_PREFIXES.some((prefix) => url.startsWith(prefix))) {
      res.setHeader('Cross-Origin-Opener-Policy', 'same-origin-allow-popups');
      next();
      return;
    }
    res.setHeader('Cross-Origin-Opener-Policy', 'same-origin');
    res.setHeader('Cross-Origin-Embedder-Policy', 'require-corp');
    next();
  };

  return {
    name: 'security-headers-plugin',
    configureServer(server) {
      server.middlewares.use(handler);
    },
    configurePreviewServer(server) {
      server.middlewares.use(handler);
    },
  };
}

function gitRevisionPlugin(gitHash: string, isBuild: boolean): Plugin {
  const isPublished = isHeadCommitPublished();
  return {
    name: 'git-revision-plugin',
    buildStart() {
      if (isBuild) {
        verifyGitStatusForBuild();
      }
    },
    transformIndexHtml(html) {
      return injectGitRevisionIntoHtml(html, gitHash, isPublished);
    },
  };
}

export default defineConfig(({command, mode}) => {
  const gitHash = getGitCommitHash();
  const isStrictProdBuild =
      command === 'build' && mode !== 'test' && mode !== 'staging';

  const binAssetVersions =
      collectBinAssetVersions(resolve(__dirname, 'public/bin'));

  return {
    define: {
      __BIN_ASSET_VERSIONS__: JSON.stringify(binAssetVersions),
      // Files the build did not see still get a per-build version, so an
      // unversioned URL is never cached for a year.
      __BIN_ASSET_FALLBACK_VERSION__: JSON.stringify(`build-${Date.now()}`),
    },
    plugins: [
      crossbenchVirtualFilesPlugin(command === 'build'),
      securityHeadersPlugin(),
      gitRevisionPlugin(gitHash, isStrictProdBuild),
    ],
    worker: {
      format: 'es',
    },
    optimizeDeps: {
      exclude: ['pyodide'],
    },
    server: {
      host: '127.0.0.1',
      fs: {
        allow: [searchForWorkspaceRoot(process.cwd())],
        deny: ['.env', '.env.*', '**/.git/**'],
      },
      proxy: {
        '/gcs-proxy': {
          target: 'https://storage.googleapis.com',
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/gcs-proxy/, ''),
        },
      },
    },
    preview: {
      host: '127.0.0.1',
    },
    build: {
      target: 'es2022',
      rollupOptions: {
        input: {
          main: resolve(__dirname, 'index.html'),
          auth: resolve(__dirname, 'auth.html'),
          privacy: resolve(__dirname, 'privacy.html'),
        },
      },
    },
    test: {
      globals: true,
      environment: 'happy-dom',
      setupFiles: ['./tests/setup.ts'],
      include: ['tests/**/*.test.ts'],
      pool: 'forks',
    },
  };
});

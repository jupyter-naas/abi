import { defineConfig, globalIgnores } from 'eslint/config';
import nextVitals from 'eslint-config-next/core-web-vitals';

/**
 * The rules eslint-config-next 16 adds to the ones this app was written under: the React
 * Compiler's (eslint-plugin-react-hooks 7) and one of Next's. Off until the code is brought
 * to them; to adopt one, delete its line and fix what it reports.
 */
const NOT_ADOPTED = [
  'react-hooks/config',
  'react-hooks/error-boundaries',
  'react-hooks/gating',
  'react-hooks/globals',
  'react-hooks/immutability',
  'react-hooks/incompatible-library',
  'react-hooks/preserve-manual-memoization',
  'react-hooks/purity',
  'react-hooks/refs',
  'react-hooks/set-state-in-effect',
  'react-hooks/set-state-in-render',
  'react-hooks/static-components',
  'react-hooks/unsupported-syntax',
  'react-hooks/use-memo',
  '@next/next/no-location-assign-relative-destination',
];

export default defineConfig([
  ...nextVitals,
  {
    linterOptions: { reportUnusedDisableDirectives: 'off' },
    rules: {
      'react/no-unescaped-entities': 'off',
      '@next/next/no-img-element': 'warn',
      'react-hooks/exhaustive-deps': 'warn',
      ...Object.fromEntries(NOT_ADOPTED.map((rule) => [rule, 'off'])),
    },
  },
  globalIgnores(['.next/**', '.next-dev/**', 'next-env.d.ts', 'public/**']),
]);

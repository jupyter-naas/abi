/**
 * The runtime config the root layout writes into every page
 * (`window.__NEXUS_RUNTIME_CONFIG__`), from the server's environment. The middleware
 * reads the same values for the page's Content-Security-Policy (`lib/security-headers.ts`).
 */
export type ServerRuntimeConfig = {
  apiUrl: string;
  env: string;
  websocketPath: string;
  frontendUrl: string;
};

export function serverRuntimeConfig(env: NodeJS.ProcessEnv = process.env): ServerRuntimeConfig {
  return {
    apiUrl: env.NEXUS_API_URL || env.NEXT_PUBLIC_API_URL || '',
    env: env.NEXUS_ENV || env.NEXT_PUBLIC_NEXUS_ENV || 'local',
    websocketPath: env.NEXUS_WS_PATH || env.NEXT_PUBLIC_WS_PATH || '/ws/socket.io',
    frontendUrl: env.NEXUS_FRONTEND_URL || env.NEXT_PUBLIC_FRONTEND_URL || '',
  };
}

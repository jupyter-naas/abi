/**
 * Registry of docker-compose services that expose a web UI, embedded under
 * Settings > Services.
 *
 * Host resolution: NEXT_PUBLIC_PUBLIC_WEB_HOST wins when set; otherwise the
 * host actually used to reach Nexus is reused (the browser's hostname),
 * so production traffic resolves to the real service IP/domain instead of
 * falling back to localhost. The port comes from each service's published
 * docker-compose port; there is no per-service host override.
 *
 * Services without a published host port are reached through their Caddy
 * subdomain (Forgejo at git.<host>, Coder at coder.<host>).
 *
 * Services that need a login (RabbitMQ, Fuseki) are not auto-authenticated:
 * their credentials live in .env but aren't passed into the nexus-web
 * container's environment, and the browser can't reach the Python API from
 * inside that container to broker them either. Auto-login would need that
 * plumbing added in docker-compose.yml first, so for now these just show
 * their normal login screen.
 */
import { msg, type Message } from '@/i18n/message';

export interface DockerService {
  id: string;
  /** The product's name (Fuseki, MinIO…): the same in every language. */
  label: string;
  description: Message;
  /** Published host port. Omitted for services reached through a Caddy subdomain. */
  port?: number;
  /** Caddy subdomain of the Nexus host (e.g. `git` → https://git.<host>), used when there is no port. */
  subdomain?: string;
  path?: string;
  /**
   * False when the service refuses to be rendered in an iframe (sends
   * X-Frame-Options: DENY / restrictive CSP frame-ancestors). The UI then
   * shows an "open in new tab" card instead of a blank embed. Defaults to true.
   */
  embeddable?: boolean;
}

export const DOCKER_SERVICES: DockerService[] = [
  {
    id: 'dagster',
    label: 'Dagster',
    description: msg('settings.workspace.shared.dockerServices.dagster'),
    port: 3001,
  },
  {
    id: 'fuseki',
    label: 'Fuseki',
    description: msg('settings.workspace.shared.dockerServices.fuseki'),
    port: 3030,
  },
  {
    id: 'qdrant',
    label: 'Qdrant',
    description: msg('settings.workspace.shared.dockerServices.qdrant'),
    port: 6333,
    path: '/dashboard',
    embeddable: false, // sends X-Frame-Options: DENY
  },
  {
    id: 'minio',
    label: 'MinIO',
    description: msg('settings.workspace.shared.dockerServices.minio'),
    port: 9001,
    path: '/login',
    embeddable: false, // sends X-Frame-Options: DENY + restrictive CSP
  },
  {
    id: 'rabbitmq',
    label: 'RabbitMQ',
    description: msg('settings.workspace.shared.dockerServices.rabbitmq'),
    port: 15672,
  },
  {
    id: 'redis-commander',
    label: 'Redis Commander',
    description: msg('settings.workspace.shared.dockerServices.redis-commander'),
    port: 8082,
  },
  {
    id: 'streamlit',
    label: 'Streamlit',
    description: msg('settings.workspace.shared.dockerServices.streamlit'),
    port: 8501,
  },
  {
    id: 'forgejo',
    label: 'Forgejo',
    description: msg('settings.workspace.shared.dockerServices.forgejo'),
    subdomain: 'git',
    embeddable: false, // sends X-Frame-Options: SAMEORIGIN
  },
  {
    id: 'coder',
    label: 'Coder',
    description: msg('settings.workspace.shared.dockerServices.coder'),
    subdomain: 'coder',
    embeddable: false, // refuses to be framed by another origin
  },
  {
    id: 'yasgui',
    label: 'YasGUI',
    description: msg('settings.workspace.shared.dockerServices.yasgui'),
    port: 3000,
  },
];

/**
 * Bare hostname Nexus is actually being reached on right now, so service
 * links resolve correctly in production instead of defaulting to localhost.
 *
 * Order: explicit override, then the browser's own hostname, then localhost
 * as a last resort for contexts with neither (server-side rendering, local
 * tooling).
 */
export function resolveServiceHost(): string {
  const explicit = process.env.NEXT_PUBLIC_PUBLIC_WEB_HOST;
  const raw = explicit || (typeof window !== 'undefined' ? window.location.hostname : null) || 'localhost';
  return (
    raw
      .replace(/^https?:\/\//, '')
      .split('/')[0]
      .split(':')[0] || 'localhost'
  );
}

/** Build a service's URL against the currently reachable host. */
export function buildServiceUrl(service: DockerService, host: string, protocol?: string): string {
  if (service.port === undefined && service.subdomain) {
    // Caddy serves subdomains over TLS only.
    return `https://${service.subdomain}.${host}${service.path ?? ''}`;
  }
  const resolvedProtocol = protocol || process.env.NEXT_PUBLIC_WEB_PROTOCOL || 'http';
  return `${resolvedProtocol}://${host}:${service.port}${service.path ?? ''}`;
}

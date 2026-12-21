import {
  Activity,
  Boxes,
  Cpu,
  Database,
  FileText,
  GitBranch,
  HardDrive,
  History,
  KeyRound,
  Layers,
  Mail,
  Table2,
  TerminalSquare,
  Waypoints,
  type LucideIcon,
  GraphStar,
} from 'lucide-react';
import { DOCKER_SERVICES, type DockerService } from '@/lib/docker-services';
import { msg, type Message, type Text } from '@/i18n/message';

/** A service from the `services:` section of config.yaml, as `GET /api/admin/services` returns it. */
export interface ConfiguredService {
  id: string;
  adapters: string[];
}

/** A service's name and description are `settings.workspace.shared.platformServices.<id>`. */
interface PlatformServiceInfo {
  icon: LucideIcon;
  /** Adapter → id of the docker service (lib/docker-services.ts) whose web UI manages it. */
  webUi?: Record<string, string>;
}

const PLATFORM_SERVICES: Record<PlatformServiceId, PlatformServiceInfo> = {
  model_registry: { icon: Cpu },
  secret: { icon: KeyRound },
  object_storage: {
    icon: HardDrive,
    webUi: { s3: 'minio' },
  },
  triple_store: {
    icon: GraphStar,
    webUi: { apache_jena_tdb2: 'fuseki' },
  },
  vector_store: {
    icon: Layers,
    webUi: { qdrant: 'qdrant' },
  },
  bus: {
    icon: Waypoints,
    webUi: { rabbitmq: 'rabbitmq' },
  },
  kv: {
    icon: Database,
    webUi: { redis: 'redis-commander' },
  },
  email: { icon: Mail },
  source_control: {
    icon: GitBranch,
    webUi: { forgejo: 'forgejo' },
  },
  coding_environment: {
    icon: TerminalSquare,
    webUi: { coder: 'coder' },
  },
  document: { icon: FileText },
  dataset: { icon: Table2 },
  activity_log: { icon: History },
  event: { icon: Activity },
  cache: { icon: Boxes },
};

type PlatformServiceId =
  | 'model_registry' | 'secret' | 'object_storage' | 'triple_store' | 'vector_store' | 'bus' | 'kv' | 'email'
  | 'source_control' | 'coding_environment' | 'document' | 'dataset' | 'activity_log' | 'event' | 'cache';

const isKnown = (id: string): id is PlatformServiceId => Object.prototype.hasOwnProperty.call(PLATFORM_SERVICES, id);

const serviceText = (id: PlatformServiceId, part: 'label' | 'description'): Message =>
  msg(`settings.workspace.shared.platformServices.${id}.${part}`);

export interface PlatformServiceRow {
  id: string;
  /** A message of the catalog; an unknown service's id, made readable. */
  label: Text;
  description: Text;
  icon: LucideIcon;
  adapters: string[];
  /** The web UI that manages this service, when its adapter has one. */
  webUi?: DockerService;
}

function humanize(id: string): string {
  const words = id.replace(/_/g, ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** Label, icon, description and web UI for each configured service. */
export function describePlatformServices(services: ConfiguredService[]): PlatformServiceRow[] {
  return services.map(({ id, adapters }) => {
    const info = isKnown(id) ? PLATFORM_SERVICES[id] : undefined;
    const webUiId = adapters.map((adapter) => info?.webUi?.[adapter]).find(Boolean);
    return {
      id,
      label: isKnown(id) ? serviceText(id, 'label') : humanize(id),
      description: isKnown(id) ? serviceText(id, 'description') : '',
      icon: info?.icon ?? Boxes,
      adapters,
      webUi: DOCKER_SERVICES.find((service) => service.id === webUiId),
    };
  });
}

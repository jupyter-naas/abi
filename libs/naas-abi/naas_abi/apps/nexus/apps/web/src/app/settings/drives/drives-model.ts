/**
 * Platform Settings › Drives: the pure part (the API's words for a refusal). No React: the
 * middleware reads the path too.
 */
import { msg, type Text } from '@/i18n/message';

/** Platform Settings › Drives. */
export const PLATFORM_DRIVES_PATH = '/settings/drives';

export type DriveStatus = 'reachable' | 'unreachable';

/** A part of where a drive keeps its files (`bucket`: `abi`). */
export interface DriveLocationPart {
  label: string;
  value: string;
}

/** A drive as `GET /api/platform/drives` answers it: never a credential. */
export interface PlatformDrive {
  id: string;
  name: string;
  type: string;
  provider: string;
  /** The configured adapter (`s3`, `fs`…). */
  adapter: string;
  location: DriveLocationPart[];
  status: DriveStatus;
}

/** "bucket abi, prefix datastore", or "" when the drive names no location. */
export function driveLocationText(drive: Pick<PlatformDrive, 'location'>): string {
  return drive.location.map((part) => `${part.label} ${part.value}`).join(', ');
}

/** The API's `detail` as received, else the refusal in the page's language. */
export function errorText(status: number, body: unknown): Text {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === 'string' && detail) return detail;
  if (status === 403) return msg('settings.platform.drives.forbidden');
  if (status === 0) return msg('settings.platform.api.noAnswer');
  return msg('settings.platform.api.answered', { status });
}

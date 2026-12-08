import { redirect } from 'next/navigation';
import { systemViewPath } from '../system/system-tabs';

/** The Activity group opens on its first page, Events. */
export default function ActivityIndexPage() {
  redirect(systemViewPath('events'));
}

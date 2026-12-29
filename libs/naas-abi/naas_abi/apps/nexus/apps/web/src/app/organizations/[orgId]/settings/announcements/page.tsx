'use client';

import { useParams } from 'next/navigation';
import { AnnouncementsSettings } from '@/components/announcements/announcements-settings';

/** Organization Settings › Announcements: for its people. */
export default function OrganizationAnnouncementsPage() {
  return <AnnouncementsSettings place={{ level: 'organization', id: useParams().orgId as string }} />;
}

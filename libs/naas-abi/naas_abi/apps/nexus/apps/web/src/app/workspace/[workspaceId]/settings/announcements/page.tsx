'use client';

import { useParams } from 'next/navigation';
import { AnnouncementsSettings } from '@/components/announcements/announcements-settings';

/** Workspace Settings › Announcements: for its people. */
export default function WorkspaceAnnouncementsPage() {
  return <AnnouncementsSettings place={{ level: 'workspace', id: useParams().workspaceId as string }} />;
}

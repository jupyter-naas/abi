import { AnnouncementsSettings } from '@/components/announcements/announcements-settings';

/** Platform Settings › Announcements: for everyone signed in. */
export default function PlatformAnnouncementsPage() {
  return <AnnouncementsSettings place={{ level: 'platform' }} />;
}

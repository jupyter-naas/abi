import { Dialog } from '@/components/ui/dialog';
import type { CurrentAnnouncement } from '@/lib/announcements';
import { ANNOUNCEMENT_ICONS } from './announcement-bar';
import AnnouncementMessage from './announcement-message';

/** An announcement read whole: its title, which the banner may cut, and its message. */
export default function AnnouncementDetails({
  announcement: { type, title, message },
  onClose,
}: {
  announcement: CurrentAnnouncement;
  onClose: () => void;
}) {
  const Icon = ANNOUNCEMENT_ICONS[type];
  return (
    <Dialog
      title={title}
      size="sm"
      icon={<Icon size={18} aria-hidden="true" />}
      tone={type === 'critical' ? 'danger' : 'neutral'}
      onClose={onClose}
    >
      {message ? <AnnouncementMessage>{message}</AnnouncementMessage> : null}
    </Dialog>
  );
}

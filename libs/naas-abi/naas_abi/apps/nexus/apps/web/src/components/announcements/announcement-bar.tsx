import type { ReactNode, Ref } from 'react';
import { useTranslations } from 'next-intl';
import { AlertTriangle, Info, OctagonAlert, type LucideIcon } from 'lucide-react';
import type { AnnouncementType } from '@/lib/announcements';
import { cn } from '@/lib/utils';
import './announcements.css';

/** One icon per type, so that none is told by its color alone. */
export const ANNOUNCEMENT_ICONS: Record<AnnouncementType, LucideIcon> = {
  info: Info,
  warning: AlertTriangle,
  critical: OctagonAlert,
};

/** The line of an announcement: its type, its title, then its controls. The banner and its preview. */
export function AnnouncementBar({
  type,
  title,
  titleRef,
  live = false,
  className,
  children,
}: {
  type: AnnouncementType;
  title: ReactNode;
  titleRef?: Ref<HTMLSpanElement>;
  /** Read out by a screen reader when it appears: at once when critical. */
  live?: boolean;
  className?: string;
  children?: ReactNode;
}) {
  const t = useTranslations('shell.announcements');
  const Icon = ANNOUNCEMENT_ICONS[type];
  return (
    <div className={cn('announcement-bar', className)} data-announcement-type={type}>
      <Icon size={16} aria-hidden="true" className="shrink-0" />
      <span
        ref={titleRef}
        className="announcement-title"
        role={live ? (type === 'critical' ? 'alert' : 'status') : undefined}
      >
        <span className="sr-only">{t(`types.${type}`)} </span>
        <bdi>{title}</bdi>
      </span>
      {children}
    </div>
  );
}

'use client';

import { useTranslations } from 'next-intl';
import { Dialog } from '@/components/ui/dialog';
import { AddPeople } from './add-people';

type AddPeopleProps = Parameters<typeof AddPeople>[0];

/**
 * Invite user (Workspace settings › Users › Invite user): the search for a person by name or
 * email, in a modal dialog. Someone of the workspace's organization is added to it (Add to
 * workspace) or added and sent an invitation (Invite & send invitation), then it closes; with no
 * match, Create user opens the create page prefilled. Escape closes the suggestions first, then
 * the dialog.
 */
export function AddPeopleDialog({
  open,
  onClose,
  onAdded,
  ...props
}: AddPeopleProps & { open: boolean; onClose: () => void }) {
  const t = useTranslations('people.addPeople');
  return (
    <Dialog
      open={open}
      size="lg"
      title={t('dialogTitle')}
      description={<>{t('dialogDescription')}</>}
      onClose={onClose}
    >
      <AddPeople
        {...props}
        autoFocus
        onAdded={async (candidate, emailSent) => {
          await onAdded(candidate, emailSent);
          onClose();
        }}
      />
    </Dialog>
  );
}

'use client';

import { useTranslations } from 'next-intl';
import { SearchPicker } from '@/components/shell/sidebar/search-picker';
import { useText } from '@/i18n/message';
import type { FileView } from '@/lib/file-views';
import {
  FILES_DRIVES,
  filesDriveFrom,
  filesSourceFrom,
  viewChoices,
  type FilesDrive,
  type FilesSource,
} from '../lib/drive-label';

export type FilesViewPickerProps = {
  /** The views the caller may open (`GET /api/files/views`). */
  views: readonly FileView[];
  drive: FilesDrive;
  /** The View picker's choice: All Views or one view. */
  view: FilesSource;
  onDriveChange: (drive: FilesDrive) => void;
  onViewChange: (view: FilesSource) => void;
};

const [ALL_DRIVES, ...DRIVES] = FILES_DRIVES;

/**
 * The Files sidebar's Drive and View pickers, the ontology sidebar's picker in its
 * single-choice mode, stacked: Drive above View. The View picker lists All Views,
 * then only the views the caller may open.
 */
export function FilesViewPicker({ views, drive, view, onDriveChange, onViewChange }: FilesViewPickerProps) {
  const t = useTranslations('files.viewPicker');
  const text = useText();
  const driveItems = DRIVES.map((option) => ({ value: option.value, label: text(option.label) }));
  const [allViewsChoice, ...viewChoicesOfDrive] = viewChoices(views, drive);
  const allViews = { value: allViewsChoice.value, label: text(allViewsChoice.label) };
  const viewItems = viewChoicesOfDrive.map((choice) => ({ value: choice.value, label: text(choice.label) }));
  // A view not (or no longer) listed reads as All Views until the caller picks one.
  const chosenView = viewItems.find((choice) => choice.value === view);
  const chosenDrive = driveItems.find((option) => option.value === drive);
  return (
    <div className="search-picker-stack mb-1.5" data-testid="files-view-picker">
      <SearchPicker
        single
        ariaLabel={t('chooseDrive')}
        items={driveItems}
        value={chosenDrive ? [chosenDrive.value] : []}
        onToggle={(value) => onDriveChange(filesDriveFrom(value))}
        onClear={() => onDriveChange(filesDriveFrom(ALL_DRIVES.value))}
        loading={false}
        error={null}
        label={chosenDrive?.label ?? text(ALL_DRIVES.label)}
        allLabel={text(ALL_DRIVES.label)}
        noun={t('drives')}
      />
      <SearchPicker
        single
        ariaLabel={t('chooseView')}
        items={viewItems}
        value={chosenView ? [chosenView.value] : []}
        onToggle={(value) => onViewChange(filesSourceFrom(value) ?? allViews.value)}
        onClear={() => onViewChange(allViews.value)}
        loading={false}
        error={null}
        label={chosenView?.label ?? allViews.label}
        allLabel={allViews.label}
        noun={t('views')}
      />
    </div>
  );
}

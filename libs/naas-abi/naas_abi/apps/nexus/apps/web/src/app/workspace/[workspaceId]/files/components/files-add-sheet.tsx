'use client';

import { FileCode, FolderPlus, Upload } from 'lucide-react';
import { Dialog } from '@/components/ui/dialog';
import './files-components.css';

type FilesAddSheetProps = {
  open: boolean;
  onClose: () => void;
  onNewFile: () => void;
  onNewFolder: () => void;
  onUpload: () => void;
};

/** Files' "+" on a phone: the kit's Dialog (a bottom sheet there) with the three ways to add. */
export function FilesAddSheet({
  open,
  onClose,
  onNewFile,
  onNewFolder,
  onUpload,
}: FilesAddSheetProps) {
  const choose = (action: () => void) => () => {
    onClose();
    action();
  };

  return (
    <Dialog open={open} size="sm" title="Add" onClose={onClose}>
      <div className="files-add-sheet-actions">
        <button type="button" onClick={choose(onNewFile)}>
          <FileCode size={20} />
          New file
        </button>
        <button type="button" onClick={choose(onNewFolder)}>
          <FolderPlus size={20} />
          New folder
        </button>
        <button type="button" onClick={choose(onUpload)}>
          <Upload size={20} />
          Upload files
        </button>
      </div>
    </Dialog>
  );
}

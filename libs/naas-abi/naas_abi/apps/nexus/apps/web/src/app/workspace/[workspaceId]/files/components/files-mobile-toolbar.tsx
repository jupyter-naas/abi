'use client';

import { Grid, List, MoreVertical, Plus, RefreshCw, Search } from 'lucide-react';
import { useTranslations } from 'next-intl';
import './files-components.css';

type FilesMobileToolbarProps = {
  /** All Views is open: nothing can be added there. */
  isViewsRoot: boolean;
  loading: boolean;
  searchQuery: string;
  onSearchChange: (value: string) => void;
  viewMode: 'list' | 'grid';
  onViewModeChange: (mode: 'list' | 'grid') => void;
  onRefresh: () => void;
  onAddClick: () => void;
  menuOpen: boolean;
  onMenuToggle: (e: React.MouseEvent) => void;
};

export function FilesMobileToolbar({
  isViewsRoot,
  loading,
  searchQuery,
  onSearchChange,
  viewMode,
  onViewModeChange,
  onRefresh,
  onAddClick,
  menuOpen,
  onMenuToggle,
}: FilesMobileToolbarProps) {
  const t = useTranslations('files.toolbar');
  const tc = useTranslations('common');
  return (
    <div className="files-mobile-toolbar">
      <div className="files-mobile-toolbar-row">
        {!isViewsRoot && (
          <button type="button" onClick={onAddClick} className="files-mobile-toolbar-add">
            <Plus size={18} />
            {tc('add')}
          </button>
        )}
        <button
          type="button"
          onClick={onRefresh}
          disabled={loading}
          className={`files-mobile-toolbar-icon-btn${loading ? ' is-disabled' : ''}`}
          aria-label={tc('refresh')}
        >
          <RefreshCw size={18} className={loading ? 'animate-spin' : ''} />
        </button>
        <div className="files-mobile-toolbar-spacer" />
        <div className="relative">
          <button
            type="button"
            onClick={onMenuToggle}
            className="files-mobile-toolbar-icon-btn"
            aria-label={tc('moreActions')}
          >
            <MoreVertical size={18} />
          </button>
          {menuOpen && (
            <div className="files-mobile-toolbar-menu">
              <button
                type="button"
                onClick={() => onViewModeChange('list')}
                className={`files-mobile-toolbar-menu-item${viewMode === 'list' ? ' is-active' : ''}`}
              >
                <List size={16} />
                {t('listView')}
              </button>
              <button
                type="button"
                onClick={() => onViewModeChange('grid')}
                className={`files-mobile-toolbar-menu-item${viewMode === 'grid' ? ' is-active' : ''}`}
              >
                <Grid size={16} />
                {t('gridView')}
              </button>
            </div>
          )}
        </div>
      </div>
      <div className="files-mobile-toolbar-search">
        <Search size={16} className="files-mobile-toolbar-search-icon" />
        <input
          type="search"
          placeholder={t('searchPlaceholder')}
          value={searchQuery}
          onChange={(e) => onSearchChange(e.target.value)}
          aria-label={t('search')}
        />
      </div>
    </div>
  );
}

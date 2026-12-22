'use client'

import { useParams, useSearchParams } from 'next/navigation'
import { useTranslations } from 'next-intl'
import { GraphHeader as Header } from '@/components/graph/graph-header'
import { ExploreWorkbench } from '@/components/graph/explore/ExploreWorkbench'

/**
 * Composer: a backend-driven, Excel-like query workbench built on the /api/graph/query,
 * /columns, /facets and /search endpoints. Supersedes the legacy /graph/explore page
 * (whose tab is now hidden). A `?view_id=` param (set by the left "Composer" submenu) loads a
 * saved view on mount.
 */
export default function ExploreNextPage() {
  const t = useTranslations('graph.explore.composer')
  const params = useParams()
  const searchParams = useSearchParams()
  const workspaceId = typeof params.workspaceId === 'string' ? params.workspaceId : ''
  const viewIdToLoad = searchParams.get('view_id')

  return (
    <div className="flex h-full flex-col">
      <Header title={t('title')} />
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
          <div className="min-h-0 flex-1 overflow-hidden">
            <ExploreWorkbench key={workspaceId} workspaceId={workspaceId} viewIdToLoad={viewIdToLoad} />
          </div>
        </div>
      </div>
    </div>
  )
}

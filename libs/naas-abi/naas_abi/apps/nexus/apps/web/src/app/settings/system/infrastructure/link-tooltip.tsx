import { useTranslations } from 'next-intl';
import { describeDependency, type Dependency } from './graph-model';
export type LinkHover = { edge: Dependency; x: number; y: number } | null;
export function LinkTooltip({ hover }: { hover: LinkHover }) {
  const t = useTranslations('settings.platform.system.infrastructure');
  if (!hover) return null;
  const description = describeDependency(hover.edge);
  return <div className="infrastructure-link-tooltip" role="tooltip" style={{ left: hover.x, top: hover.y }}><strong>{description.title}</strong><span>{description.detail}</span><small>{t('relationships', { count: hover.edge.count })}</small></div>;
}

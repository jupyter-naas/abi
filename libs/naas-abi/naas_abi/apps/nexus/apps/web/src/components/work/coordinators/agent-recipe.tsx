'use client';

/**
 * What a work agent (a coordinator, a Master) works with. With a session, its session's own
 * line; a session that the person may not read shows what its recipe asks for, never as the
 * real values. With no session yet: the recipe in words, that its next start uses.
 */
import { AgentSettingsLine } from '@/components/agent-session/agent-settings-line';
import { askedSettings } from '@/lib/agent-sessions/settings';
import type { AgentSession } from '@/lib/agent-sessions/types';
import type { CoordinatorRecipe } from '@/lib/work/coordinators';
import type { RecipeOption } from '@/lib/work/types';
import { useTranslations } from 'next-intl';
import { profileName, recipeWords } from './recipe-words';

export function AgentRecipe({
  sessionId,
  sessions,
  recipe,
  inherits = false,
  profiles,
  providers,
}: {
  sessionId: string | null;
  /** The sessions read as the person (`useReadSessions`). */
  sessions: ReadonlyMap<string, AgentSession | null>;
  recipe: CoordinatorRecipe;
  inherits?: boolean;
  profiles: readonly RecipeOption[];
  providers?: Readonly<Record<string, string>>;
}) {
  const t = useTranslations('work.coordinators.list');
  if (!sessionId) return <>{recipeWords(recipe, profiles, inherits, providers)}</>;
  const settings =
    sessions.get(sessionId)?.settings ??
    askedSettings(profileName(recipe.provider, profiles, providers), recipe.model, recipe.effort);
  return (
    <>
      <AgentSettingsLine settings={settings} />
      {inherits && ` · ${t('default')}`}
    </>
  );
}

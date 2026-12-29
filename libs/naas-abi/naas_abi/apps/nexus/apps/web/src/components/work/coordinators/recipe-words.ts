/** A recipe in words, as its next start uses it. */
import { msg, translate } from '@/i18n/message';
import { profileOf, type CoordinatorRecipe } from '@/lib/work/coordinators';
import type { RecipeOption } from '@/lib/work/types';

/** The name of the agent profile that a recipe's provider names. */
export function profileName(
  provider: string,
  profiles: readonly RecipeOption[],
  providers?: Readonly<Record<string, string>>,
): string {
  const id = profileOf(provider, providers);
  return profiles.find((p) => p.id === id)?.name ?? id;
}

/** "Profile A · model-a · high", or "Default" when it inherits. */
export function recipeWords(
  recipe: CoordinatorRecipe | null,
  profiles: readonly RecipeOption[],
  inherits = false,
  providers?: Readonly<Record<string, string>>,
): string {
  if (!recipe) return translate(msg('work.coordinators.list.default'));
  const words = [profileName(recipe.provider, profiles, providers), recipe.model, recipe.effort].filter(Boolean).join(' · ');
  return inherits ? translate(msg('work.coordinators.list.inherited', { words })) : words;
}

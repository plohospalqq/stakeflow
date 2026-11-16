/**
 * The dictionaries. English ships with the app; Ukrainian and Norwegian are separate chunks
 * fetched when a reader needs them: together they were a third of the first download, for
 * text most readers never see.
 */
import { en } from './en';
import type { Dict, Lang } from './types';

const loaders: Record<Exclude<Lang, 'en'>, () => Promise<Dict>> = {
  uk: () => import('./uk').then((module) => module.uk),
  nb: () => import('./nb').then((module) => module.nb),
};

const loaded: Partial<Record<Lang, Dict>> = { en };

export function isLoaded(lang: Lang): boolean {
  return loaded[lang] !== undefined;
}

/** The dictionary of a language once it has arrived; English until then. */
export function dictFor(lang: Lang): Dict {
  return loaded[lang] ?? en;
}

/** Fetches a language's dictionary (once). Rejects when the chunk cannot be loaded. */
export async function loadDict(lang: Lang): Promise<Dict> {
  const have = loaded[lang];
  if (have) return have;
  if (lang === 'en') return en;
  const dict = await loaders[lang]();
  loaded[lang] = dict;
  return dict;
}

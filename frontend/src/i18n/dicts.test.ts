import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// The test setup loads every dictionary up front; these tests start from a fresh registry,
// the way a browser does.
beforeEach(() => vi.resetModules());
afterEach(() => {
  window.localStorage.clear();
  vi.resetModules();
});

describe('dictionaries on demand', () => {
  it('ships English and falls back to it until another language has arrived', async () => {
    const { dictFor, isLoaded, loadDict } = await import('./dicts');
    expect(isLoaded('en')).toBe(true);
    expect(isLoaded('uk')).toBe(false);
    expect(dictFor('uk').nav.map).toBe('Map');

    const uk = await loadDict('uk');
    expect(isLoaded('uk')).toBe(true);
    expect(dictFor('uk')).toBe(uk);
    expect(uk.nav.map).toBe('Карта');
    // Loaded once: the second call hands back the same object
    expect(await loadDict('uk')).toBe(uk);
  });

  it('switches language only once its dictionary is here, and keeps the last choice', async () => {
    const { useLangStore } = await import('@/stores/language');
    const { isLoaded } = await import('./dicts');
    expect(useLangStore.getState().lang).toBe('en');

    useLangStore.getState().setLang('uk');
    useLangStore.getState().setLang('nb');
    // Nothing has arrived yet: still English on screen, but the choice is remembered
    expect(useLangStore.getState().lang).toBe('en');
    expect(window.localStorage.getItem('stakeflow-lang')).toBe('nb');

    await vi.waitFor(() => expect(useLangStore.getState().lang).toBe('nb'));
    expect(document.documentElement.lang).toBe('nb');
    // The earlier request finished too, and did not override the later one
    await vi.waitFor(() => expect(isLoaded('uk')).toBe(true));
    expect(useLangStore.getState().lang).toBe('nb');

    useLangStore.getState().setLang('en');
    expect(useLangStore.getState().lang).toBe('en');
  });
});

/**
 * Internationalization (i18n) module for the Stitch Manager application.
 * Provides type-safe localization with English translations.
 *
 * Locale dictionaries are code-split: only the active locale is fetched and
 * parsed at boot (the inactive one would otherwise add ~250 KiB of dead
 * weight to the startup chunk). `ensureLocale()` must complete before the
 * first render — main.tsx awaits it — and `t()` keeps its synchronous shape
 * by reading the registered dictionary directly.
 */

import type { Translations } from './i18n/types';
import { lookupPluginBundle } from './i18nPluginBundles';

export type { Translations } from './i18n/types';

// ============================================
// Translations Registry
// ============================================

type LocaleModule = { en: Translations } | { ru: Translations };

const loaders: Record<string, () => Promise<LocaleModule>> = {
  en: () => import('./locales/en'),
  ru: () => import('./locales/ru'),
};

/** Loaded dictionaries — populated by ensureLocale / registerLocale. */
export const translations: Record<string, Translations> = {};

const loadedLocales = new Set<string>();
const pendingLoads = new Map<string, Promise<boolean>>();

/**
 * Register an already-imported dictionary. Used by the Jest setup (both
 * locales are registered there synchronously) and by ensureLocale itself.
 */
export function registerLocale(locale: string, dict: Translations): void {
  translations[locale] = dict;
  loadedLocales.add(locale);
}

/**
 * Fetch and register a locale dictionary if it is not loaded yet.
 * Safe to call concurrently — in-flight loads are shared.
 * Returns false for locales with no registered loader.
 */
export function ensureLocale(locale: string): Promise<boolean> {
  if (loadedLocales.has(locale)) return Promise.resolve(true);
  const loader = loaders[locale];
  if (!loader) return Promise.resolve(false);

  let pending = pendingLoads.get(locale);
  if (!pending) {
    pending = loader()
      .then(mod => {
        const dict = (mod as Record<string, Translations>)[locale];
        if (!dict) return false;
        registerLocale(locale, dict);
        return true;
      })
      .catch(err => {
        console.warn(`Failed to load locale "${locale}":`, err);
        return false;
      })
      .finally(() => {
        pendingLoads.delete(locale);
      });
    pendingLoads.set(locale, pending);
  }
  return pending;
}

// ============================================
// State Management
// ============================================

let currentLocale = 'en';

/**
 * Get the current locale
 */
export function getLocale(): string {
  return currentLocale;
}

/**
 * Set the current locale. The dictionary must already be loaded
 * (ensureLocale) for `t()` to resolve — callers switching languages
 * should await ensureLocale first.
 * @param locale - The locale code (e.g., 'en', 'ru')
 */
export function setLocale(locale: string): void {
  if (loaders[locale] || loadedLocales.has(locale)) {
    currentLocale = locale;
  } else {
    console.warn(`Locale "${locale}" not found, falling back to "en"`);
    currentLocale = 'en';
  }
}

// ============================================
// Translation Helper Function
// ============================================

/**
 * Get a translation by dot-notation key path
 * @param key - Dot-notation path to the translation (e.g., 'accounts.title')
 * @param params - Optional parameters for interpolation (e.g., { count: 5 })
 * @returns The translated string or the key if not found
 *
 * @example
 * t('common.save') // Returns 'Save'
 * t('accounts.deleteConfirm', { count: 5 }) // Returns 'Delete 5 accounts?'
 * t('time.minutesAgo', { count: 10 }) // Returns '10m ago'
 */
export function t(key: string, params?: Record<string, string | number>): string {
  const keys = key.split('.');
  // The active dictionary; fall back to English when the active locale has
  // not finished loading (or lacks the key mid-switch).
  let value: unknown = translations[currentLocale] ?? translations['en'];

  for (const k of keys) {
    if (value && typeof value === 'object' && k in value) {
      value = (value as Record<string, unknown>)[k];
    } else {
      // Plugin i18n bundle fallback: keys shaped plugin.{id}.{key} resolve
      // from bundles registered at runtime (see i18nPluginBundles.ts).
      // Consulted only AFTER core locale lookup fails and BEFORE returning
      // the raw key, so existing core keys are unaffected.
      if (key.startsWith('plugin.')) {
        const pluginValue = lookupPluginBundle(key, currentLocale);
        if (typeof pluginValue === 'string') {
          value = pluginValue;
          break;
        }
      }
      console.warn(`Translation key "${key}" not found for locale "${currentLocale}"`);
      return key;
    }
  }

  if (typeof value !== 'string') {
    console.warn(`Translation key "${key}" does not resolve to a string`);
    return key;
  }

  // Handle parameter interpolation
  if (params) {
    return value.replace(/\{(\w+)\}/g, (_, paramKey) => {
      return params[paramKey]?.toString() ?? `{${paramKey}}`;
    });
  }

  return value;
}

// ============================================
// Type-safe Translation Keys Helper
// ============================================

type PathsToStringProps<T> = T extends string
  ? []
  : {
    [K in Extract<keyof T, string>]: [K, ...PathsToStringProps<T[K]>];
  }[Extract<keyof T, string>];

type Join<T extends string[], D extends string> = T extends []
  ? never
  : T extends [infer F]
  ? F
  : T extends [infer F, ...infer R]
  ? F extends string
  ? `${F}${D}${Join<Extract<R, string[]>, D>}`
  : never
  : string;

export type TranslationKey = Join<PathsToStringProps<Translations>, '.'>;

/**
 * Type-safe translation function
 * Use this when you want TypeScript to validate your translation keys
 */
export function tt(key: TranslationKey, params?: Record<string, string | number>): string {
  return t(key, params);
}

// ============================================
// Exports
// ============================================

export default { translations, t, tt, getLocale, setLocale, ensureLocale, registerLocale };

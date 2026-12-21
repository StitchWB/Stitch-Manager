import { useCallback, useEffect, useMemo, useState } from 'react';
import { Command, useCommandState } from 'cmdk';
import { t } from '@/lib/i18n';
import { Check, ChevronDown, Cpu, Search, Star } from 'lucide-react';

import { cn } from '../../lib/utils';
import type { ProviderInfo } from '../../lib/backend';
import type { ProviderName } from '../../types/ui';
import { ButtonBase, IconButton, ProviderLogo, SearchPaletteDialog, Tooltip, hasProviderIcon } from '@/components/ui';
import { useUIPreferencesStore } from '../../stores/uiPreferences';

interface ProviderSelectorProps {
  activeProvider: ProviderName;
  onProviderChange: (provider: ProviderName) => void;
  disabled?: boolean;
  /**
   * Provider plugins from the backend `get_providers` command.
   * Empty by default — each provider is a separate plugin installed from
   * the Marketplace. The parent renders an EmptyState when this is empty.
   */
  providers: ProviderInfo[];
}

/** Category display order; unknown categories append after these. */
const CATEGORY_ORDER = ['ide', 'ai', 'cloud', 'git', 'other'] as const;

/** Deterministic hue for the monogram fallback so long-tail providers are visually distinct. */
function providerHue(id: string): number {
  let hash = 0;
  for (let i = 0; i < id.length; i += 1) {
    hash = (hash * 31 + id.charCodeAt(i)) % 360;
  }
  return hash;
}

function ProviderIcon({ id, label, size = 20 }: { id: string; label: string; size?: number }) {
  if (hasProviderIcon(id)) {
    return <ProviderLogo provider={id} size={size} />;
  }
  const hue = providerHue(id);
  return (
    <div
      style={{
        width: size,
        height: size,
        backgroundColor: `hsl(${hue} 60% 45% / 0.25)`,
        color: `hsl(${hue} 90% 72%)`,
        fontSize: Math.max(9, size * 0.42),
      }}
      className="rounded-md flex items-center justify-center font-bold shrink-0 select-none"
    >
      {label.slice(0, 2).toUpperCase()}
    </div>
  );
}

function providerIdFromPaletteValue(value: string): string {
  const separatorIndex = value.indexOf(':');
  return separatorIndex >= 0 ? value.slice(separatorIndex + 1) : value;
}

/**
 * cmdk owns the highlighted value inside the dialog context. This invisible
 * child bridges that state to the provider picker so the documented F
 * shortcut can toggle the highlighted row without selecting it.
 */
function FavoriteShortcutHandler({ onToggleFavorite }: { onToggleFavorite: (providerId: string) => void }) {
  const highlightedValue = useCommandState(state => state.value);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() !== 'f' || event.ctrlKey || event.metaKey || event.altKey) {
        return;
      }
      if (!highlightedValue) {
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      onToggleFavorite(providerIdFromPaletteValue(highlightedValue));
    };

    document.addEventListener('keydown', handleKeyDown, true);
    return () => document.removeEventListener('keydown', handleKeyDown, true);
  }, [highlightedValue, onToggleFavorite]);

  return null;
}

function PickerSectionHeading({
  title,
  count,
  hint,
  marker,
}: {
  title: string;
  count: number;
  hint: string;
  marker?: string;
}) {
  return (
    <div className="flex items-baseline gap-2 px-2 pt-2.5 pb-1">
      <span className="flex min-w-0 items-center gap-1 text-[10px] uppercase tracking-wider text-slate-500 font-semibold">
        {marker && <span aria-hidden="true">{marker}</span>}
        <span>{title}</span>
      </span>
      <span className="text-[10px] text-slate-600 tabular-nums">· {count}</span>
      <span className="flex-1" />
      <span className="min-w-0 truncate text-right text-[10px] text-slate-600 normal-case">{hint}</span>
    </div>
  );
}

function ShortcutHint({ keys, label }: { keys: string; label: string }) {
  return (
    <span className="flex items-center gap-1 whitespace-nowrap">
      <kbd className="px-1 py-px bg-white/5 rounded text-[9px] text-slate-400">{keys}</kbd>
      <span>{label}</span>
    </span>
  );
}

export function ProviderSelector({
  activeProvider,
  onProviderChange,
  disabled,
  providers,
}: ProviderSelectorProps) {
  const [open, setOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');

  const favorites = useUIPreferencesStore(state => state.providerPicker?.favorites ?? []);
  const recents = useUIPreferencesStore(state => state.providerPicker?.recents ?? []);
  const toggleProviderFavorite = useUIPreferencesStore(state => state.toggleProviderFavorite);
  const pushProviderRecent = useUIPreferencesStore(state => state.pushProviderRecent);

  const selectedProvider = useMemo(
    () => providers.find(provider => provider.id === activeProvider),
    [providers, activeProvider]
  );

  const handleSelect = (providerId: string) => {
    pushProviderRecent(providerId);
    onProviderChange(providerId as ProviderName);
    setSearchQuery('');
    setOpen(false);
  };

  const handleOpenChange = (nextOpen: boolean) => {
    setOpen(nextOpen);
    if (!nextOpen) {
      setSearchQuery('');
    }
  };

  const handleShortcutToggleFavorite = useCallback(
    (providerId: string) => {
      if (providers.some(provider => provider.id === providerId)) {
        toggleProviderFavorite(providerId);
      }
    },
    [providers, toggleProviderFavorite]
  );

  const { favoriteProviders, recentProviders, categoryGroups, grouped } = useMemo(() => {
    const byId = new Map(providers.map(provider => [provider.id, provider]));
    const favoriteList = favorites
      .map(id => byId.get(id))
      .filter((provider): provider is ProviderInfo => Boolean(provider));
    const recentList = recents
      .map(id => byId.get(id))
      .filter((provider): provider is ProviderInfo => Boolean(provider));

    const hasCategories = providers.some(provider => provider.category);
    if (!hasCategories) {
      const sorted = [...providers].sort((a, b) => a.displayName.localeCompare(b.displayName));
      return {
        favoriteProviders: favoriteList,
        recentProviders: recentList,
        categoryGroups: [{
          key: 'all',
          label: t('autoReg.providerPicker.allProviders'),
          hint: t('autoReg.providerPicker.allProvidersHint'),
          items: sorted,
        }],
        grouped: false,
      };
    }

    const labelFor = (category: string) => {
      switch (category) {
        case 'ide':
          return t('autoReg.providerPicker.categoryIde');
        case 'git':
          return t('autoReg.providerPicker.categoryGit');
        case 'cloud':
          return t('autoReg.providerPicker.categoryCloud');
        case 'ai':
          return t('autoReg.providerPicker.categoryAi');
        default:
          return t('autoReg.providerPicker.categoryOther');
      }
    };

    const hintFor = (category: string) => {
      switch (category) {
        case 'ide':
          return t('autoReg.providerPicker.categoryIdeHint');
        case 'git':
          return t('autoReg.providerPicker.categoryGitHint');
        case 'cloud':
          return t('autoReg.providerPicker.categoryCloudHint');
        case 'ai':
          return t('autoReg.providerPicker.categoryAiHint');
        default:
          return t('autoReg.providerPicker.categoryOtherHint');
      }
    };

    const byCategory = new Map<string, ProviderInfo[]>();
    for (const provider of providers) {
      const category = provider.category && (CATEGORY_ORDER as readonly string[]).includes(provider.category)
        ? provider.category
        : 'other';
      const list = byCategory.get(category) ?? [];
      list.push(provider);
      byCategory.set(category, list);
    }

    const orderedKeys = [
      ...CATEGORY_ORDER.filter(key => byCategory.has(key)),
      ...[...byCategory.keys()].filter(key => !(CATEGORY_ORDER as readonly string[]).includes(key)),
    ];

    return {
      favoriteProviders: favoriteList,
      recentProviders: recentList,
      categoryGroups: orderedKeys.map(key => ({
        key,
        label: labelFor(key),
        hint: hintFor(key),
        items: (byCategory.get(key) ?? []).sort((a, b) => a.displayName.localeCompare(b.displayName)),
      })),
      grouped: true,
    };
  }, [providers, favorites, recents]);

  const activeLabel = selectedProvider?.displayName ?? activeProvider;

  const renderRow = (provider: ProviderInfo, valuePrefix: string) => {
    const isActive = activeProvider === provider.id;
    const isFavorite = favorites.includes(provider.id);
    const favoriteLabel = isFavorite
      ? t('autoReg.providerPicker.removeFromFavorites')
      : t('autoReg.providerPicker.addToFavorites');

    return (
      <Command.Item
        key={`${valuePrefix}:${provider.id}`}
        value={`${valuePrefix}:${provider.id}`}
        keywords={[provider.displayName, provider.id]}
        onSelect={() => handleSelect(provider.id)}
        className={cn(
          'group flex items-center gap-2 px-2 py-1.5 rounded-md text-xs cursor-pointer transition-colors',
          'text-slate-300 data-[selected=true]:bg-white/[0.08] data-[selected=true]:text-white',
          isActive && 'bg-white/[0.04]'
        )}
      >
        <ProviderIcon id={provider.id} label={provider.displayName} size={16} />
        <span className="flex-1 min-w-0 truncate font-medium">{provider.displayName}</span>
        {provider.requiresMachineId && (
          <Tooltip content={t('autoReg.providerPicker.machineIdTooltip')} wrapperClassName="shrink-0">
            <span className="flex items-center gap-0.5 px-1 py-px rounded text-[9px] font-semibold uppercase tracking-wider bg-indigo-500/10 border border-indigo-500/30 text-indigo-300 shrink-0">
              <Cpu className="w-2.5 h-2.5" aria-hidden="true" />
              {t('autoReg.requiresMachineId')}
            </span>
          </Tooltip>
        )}
        {isActive && <Check className="w-3 h-3 text-emerald-400 shrink-0" aria-hidden="true" />}
        <IconButton
          type="button"
          size="sm"
          variant="ghost"
          tooltip={favoriteLabel}
          aria-label={favoriteLabel}
          onClick={event => {
            event.stopPropagation();
            toggleProviderFavorite(provider.id);
          }}
          className={cn(
            'shrink-0',
            isFavorite
              ? 'text-amber-400 hover:text-amber-300'
              : 'text-slate-600 hover:text-amber-300'
          )}
        >
          <Star className={cn('w-3 h-3', isFavorite && 'fill-current')} aria-hidden="true" />
        </IconButton>
      </Command.Item>
    );
  };

  const pickerFooter = (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-1.5 border-t border-white/5 shrink-0 text-[10px] text-slate-500">
      <ShortcutHint keys="↑↓" label={t('autoReg.providerPicker.shortcutMoveRowOrder')} />
      <ShortcutHint keys="Enter" label={t('autoReg.providerPicker.shortcutSelect')} />
      <ShortcutHint keys="F" label={t('autoReg.providerPicker.shortcutFavorite')} />
      <span className="flex-1" />
      <ShortcutHint keys="Esc" label={t('autoReg.providerPicker.shortcutClose')} />
    </div>
  );

  return (
    <div className="shrink-0 px-3 pt-3 pb-2">
      <ButtonBase
        type="button"
        onClick={() => {
          setSearchQuery('');
          setOpen(true);
        }}
        disabled={disabled}
        aria-haspopup="dialog"
        className={cn(
          'w-full flex items-center gap-3 rounded-xl border border-white/[0.07] bg-white/[0.025] px-3 py-2.5 text-left transition-colors',
          !disabled && 'hover:bg-white/[0.05] hover:border-white/[0.12]',
          disabled && 'cursor-not-allowed opacity-40'
        )}
      >
        <div className="w-8 h-8 rounded-lg flex items-center justify-center shrink-0 bg-white/5">
          <ProviderIcon id={String(activeProvider)} label={activeLabel} size={22} />
        </div>
        <div className="min-w-0 flex-1">
          <div className="text-[10px] uppercase tracking-wider text-slate-500">{t('uiTexts.providerLabel')}</div>
          <div className="text-sm font-semibold text-white truncate">
            {activeLabel}
          </div>
        </div>
        {selectedProvider?.requiresMachineId && (
          <span className="px-1.5 py-0.5 rounded-full text-2xs font-bold uppercase tracking-wider border bg-indigo-500/10 border-indigo-500/30 text-indigo-300 shrink-0">
            <Cpu className="w-2.5 h-2.5 inline mr-0.5" aria-hidden="true" />
            {t('autoReg.requiresMachineId')}
          </span>
        )}
        <span className="hidden sm:flex items-center gap-1 text-[10px] text-slate-500 shrink-0">
          <Search className="w-3 h-3" aria-hidden="true" />
          {t('autoReg.providerPicker.browseHint')}
        </span>
        <ChevronDown className="w-4 h-4 text-slate-500 shrink-0" aria-hidden="true" />
      </ButtonBase>

      <SearchPaletteDialog
        open={open}
        onOpenChange={handleOpenChange}
        label={t('uiTexts.providerLabel')}
        searchPlaceholder={t('autoReg.providerPicker.searchPlaceholder')}
        widthClassName="max-w-2xl"
        footer={pickerFooter}
        onSearchValueChange={setSearchQuery}
      >
        <Command.List className="flex-1 min-h-0 overflow-y-auto p-1.5 [scrollbar-gutter:stable]">
          <FavoriteShortcutHandler onToggleFavorite={handleShortcutToggleFavorite} />
          <Command.Empty className="py-6 text-center text-sm text-slate-500">
            {searchQuery.trim()
              ? t('autoReg.providerPicker.noResultsForQuery', { query: searchQuery.trim(), total: providers.length })
              : t('autoReg.providerPicker.noResults')}
          </Command.Empty>

          <Command.Group
            value="favorites"
            heading={(
              <PickerSectionHeading
                title={t('autoReg.providerPicker.favorites')}
                count={favoriteProviders.length}
                hint={t('autoReg.providerPicker.favoritesHint')}
                marker="★"
              />
            )}
          >
            <div className="grid grid-cols-2 gap-x-1">
              {favoriteProviders.length === 0 ? (
                <div className="col-span-2 flex items-center gap-2 px-2 py-1.5 text-[11px] text-slate-600">
                  <Star className="w-3 h-3 shrink-0" aria-hidden="true" />
                  <span>{t('autoReg.providerPicker.emptyFavorites')}</span>
                </div>
              ) : (
                favoriteProviders.map(provider => renderRow(provider, 'fav'))
              )}
            </div>
          </Command.Group>

          {recentProviders.length > 0 && (
            <Command.Group
              value="recent"
              heading={(
                <PickerSectionHeading
                  title={t('autoReg.providerPicker.recent')}
                  count={recentProviders.length}
                  hint={t('autoReg.providerPicker.recentHint')}
                />
              )}
            >
              <div className="grid grid-cols-2 gap-x-1">
                {recentProviders.map(provider => renderRow(provider, 'rec'))}
              </div>
            </Command.Group>
          )}

          {categoryGroups.map(group => (
            <Command.Group
              key={group.key}
              value={`category-${group.key}`}
              heading={(
                <PickerSectionHeading
                  title={group.label}
                  count={group.items.length}
                  hint={group.hint}
                />
              )}
            >
              <div className="grid grid-cols-2 gap-x-1">
                {group.items.map(provider => renderRow(provider, grouped ? `cat-${group.key}` : 'all'))}
              </div>
            </Command.Group>
          ))}
        </Command.List>
      </SearchPaletteDialog>
    </div>
  );
}

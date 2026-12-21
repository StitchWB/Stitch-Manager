import { create } from 'zustand';
import { persist } from 'zustand/middleware';

import type { ConfigTab } from '../components/registration/ConfigTabs';

// ============================================
// Types
// ============================================

interface AccountsPagePreferences {
  providerFilter: string;
  statusFilter: string;
  quotaFilter: string;
  searchQuery: string;
  tagFilter: string;
  relationFilter: string;
  entityFilter: string;
  tableVisibleColumns: AccountsTableVisibleColumns;
  sortField?: string;
  sortDirection?: 'asc' | 'desc';
}

export interface AccountsTableVisibleColumns {
  lastLogin: boolean;
  apiKey: boolean;
  quota: boolean;
}

interface LogsPagePreferences {
  levelFilter: string;
  sourceFilter: string[];
  channelFilter: string;
  searchQuery: string;
  selectedTab: 'stream' | 'grouped' | 'errors' | 'python';
  detailsPaneWidth: number;
  selectedLogId: string | null;
}

interface AutoRegPagePreferences {
  activeTab: ConfigTab;
  useRegistrationV2: boolean;

  isRunning: boolean; // Track if registration is in progress
  // Per-provider email settings
  providerEmailSettings: {
    [provider: string]: {
      emailStrategy: 'custom' | 'gmail' | 'addyio' | '33mail';
      addyioDomain?: string;
      thirtyThreeMailUsername?: string;
      gmailBase?: string;
    };
  };
}

interface ScenariosPagePreferences {
  viewMode: 'cards' | 'list';
}

interface ProviderPickerPreferences {
  favorites: string[];
  recents: string[];
}

interface DashboardPreferences {
  pinnedProviders: string[];
  collapsedSections: string[];
}

interface UIPreferencesState {
  // Global UI preferences
  activeRoute: string;
  setActiveRoute: (route: string) => void;

  // Page-specific preferences
  accountsPage: AccountsPagePreferences;
  logsPage: LogsPagePreferences;
  autoRegPage: AutoRegPagePreferences;
  scenariosPage: ScenariosPagePreferences;
  dashboard: DashboardPreferences;
  providerPicker: ProviderPickerPreferences;

  // Actions for Accounts page
  setAccountsProviderFilter: (provider: string) => void;
  setAccountsStatusFilter: (status: string) => void;
  setAccountsQuotaFilter: (quota: string) => void;
  setAccountsSearchQuery: (query: string) => void;
  setAccountsTagFilter: (tag: string) => void;
  setAccountsRelationFilter: (relation: string) => void;
  setAccountsEntityFilter: (entity: string) => void;
  setAccountsVisibleColumns: (columns: Partial<AccountsTableVisibleColumns>) => void;
  setAccountsSorting: (field: string, direction: 'asc' | 'desc') => void;
  resetAccountsFilters: () => void;

  // Actions for Logs page
  setLogsLevelFilter: (level: string) => void;
  setLogsSourceFilter: (source: string[]) => void;
  setLogsChannelFilter: (channel: string) => void;
  setLogsSearchQuery: (query: string) => void;
  setLogsSelectedTab: (tab: 'stream' | 'grouped' | 'errors' | 'python') => void;
  setLogsDetailsPaneWidth: (width: number) => void;
  setLogsSelectedLogId: (logId: string | null) => void;
  resetLogsFilters: () => void;

  // Actions for AutoReg page
  setAutoRegTab: (tab: ConfigTab) => void;
  setAutoRegV2: (enabled: boolean) => void;

  setAutoRegRunning: (running: boolean) => void;
  setProviderEmailSettings: (
    provider: string,
    settings: Partial<AutoRegPagePreferences['providerEmailSettings'][string]>
  ) => void;
  resetAutoRegPreferences: () => void;

  // Actions for Scenarios page
  setScenariosViewMode: (mode: 'cards' | 'list') => void;
  resetScenariosPreferences: () => void;

  // Actions for Dashboard
  toggleDashboardPin: (provider: string) => void;
  toggleDashboardSection: (section: string) => void;

  // Actions for the registration provider picker
  toggleProviderFavorite: (provider: string) => void;
  pushProviderRecent: (provider: string) => void;

  // Generic component preferences (for UI Kit state persistence)
  componentPreferences: Record<string, unknown>;
  setComponentPreference: (key: string, value: unknown) => void;
  getComponentPreference: <T>(key: string, defaultValue: T) => T;

  // Global reset
  resetAllPreferences: () => void;
}

// ============================================
// Default Values
// ============================================

const defaultAccountsPreferences: AccountsPagePreferences = {
  providerFilter: 'all',
  statusFilter: 'all',
  quotaFilter: 'any',
  searchQuery: '',
  tagFilter: 'all',
  relationFilter: 'all',
  entityFilter: 'accounts',
  tableVisibleColumns: {
    lastLogin: true,
    apiKey: true,
    quota: true,
  },
  sortField: 'email',
  sortDirection: 'asc',
};

const defaultLogsPreferences: LogsPagePreferences = {
  levelFilter: 'all',
  sourceFilter: [],
  channelFilter: 'all',
  searchQuery: '',
  selectedTab: 'grouped',
  detailsPaneWidth: 360,
  selectedLogId: null,
};

const defaultAutoRegPreferences: AutoRegPagePreferences = {
  activeTab: 'all',
  useRegistrationV2: false,
  isRunning: false,
  providerEmailSettings: {},
};

const defaultScenariosPreferences: ScenariosPagePreferences = {
  viewMode: 'cards',
};

const defaultDashboardPreferences: DashboardPreferences = {
  pinnedProviders: [],
  collapsedSections: [],
};

const defaultProviderPickerPreferences: ProviderPickerPreferences = {
  favorites: [],
  recents: [],
};

// ============================================
// Store
// ============================================

export const useUIPreferencesStore = create<UIPreferencesState>()(
  persist(
    set => ({
      // Global state
      activeRoute: '/',
      setActiveRoute: route => set({ activeRoute: route }),

      // Initial state
      accountsPage: defaultAccountsPreferences,
      logsPage: defaultLogsPreferences,
      autoRegPage: defaultAutoRegPreferences,
      scenariosPage: defaultScenariosPreferences,
      dashboard: defaultDashboardPreferences,
      providerPicker: defaultProviderPickerPreferences,

      // ============================================
      // Accounts Page Actions
      // ============================================

      setAccountsProviderFilter: provider => {
        set(state => ({
          accountsPage: { ...state.accountsPage, providerFilter: provider },
        }));
      },

      setAccountsStatusFilter: status => {
        set(state => ({
          accountsPage: { ...state.accountsPage, statusFilter: status },
        }));
      },

      setAccountsQuotaFilter: quota => {
        set(state => ({
          accountsPage: { ...state.accountsPage, quotaFilter: quota },
        }));
      },

      setAccountsSearchQuery: query => {
        set(state => ({
          accountsPage: { ...state.accountsPage, searchQuery: query },
        }));
      },

      setAccountsTagFilter: tag => {
        set(state => ({
          accountsPage: { ...state.accountsPage, tagFilter: tag },
        }));
      },

      setAccountsRelationFilter: relation => {
        set(state => ({
          accountsPage: { ...state.accountsPage, relationFilter: relation },
        }));
      },

      setAccountsEntityFilter: entity => {
        set(state => ({
          accountsPage: { ...state.accountsPage, entityFilter: entity },
        }));
      },

      setAccountsVisibleColumns: columns => {
        set(state => ({
          accountsPage: {
            ...state.accountsPage,
            tableVisibleColumns: {
              ...(state.accountsPage.tableVisibleColumns ??
                defaultAccountsPreferences.tableVisibleColumns),
              ...columns,
            },
          },
        }));
      },

      setAccountsSorting: (field, direction) => {
        set(state => ({
          accountsPage: { ...state.accountsPage, sortField: field, sortDirection: direction },
        }));
      },

      resetAccountsFilters: () => {
        set({ accountsPage: defaultAccountsPreferences });
      },

      // ============================================
      // Logs Page Actions
      // ============================================

      setLogsLevelFilter: level => {
        set(state => ({
          logsPage: { ...state.logsPage, levelFilter: level },
        }));
      },

      setLogsSourceFilter: source => {
        set(state => ({
          logsPage: { ...state.logsPage, sourceFilter: source },
        }));
      },

      setLogsChannelFilter: channel => {
        set(state => ({
          logsPage: { ...state.logsPage, channelFilter: channel },
        }));
      },

      setLogsSearchQuery: query => {
        set(state => ({
          logsPage: { ...state.logsPage, searchQuery: query },
        }));
      },

      setLogsSelectedTab: tab => {
        set(state => ({
          logsPage: { ...state.logsPage, selectedTab: tab },
        }));
      },

      setLogsDetailsPaneWidth: width => {
        set(state => ({
          logsPage: { ...state.logsPage, detailsPaneWidth: width },
        }));
      },

      setLogsSelectedLogId: logId => {
        set(state => ({
          logsPage: { ...state.logsPage, selectedLogId: logId },
        }));
      },

      resetLogsFilters: () => {
        set(state => ({
          logsPage: {
            ...state.logsPage,
            levelFilter: defaultLogsPreferences.levelFilter,
            sourceFilter: defaultLogsPreferences.sourceFilter,
            channelFilter: defaultLogsPreferences.channelFilter,
            searchQuery: defaultLogsPreferences.searchQuery,
          },
        }));
      },

      // ============================================
      // AutoReg Page Actions
      // ============================================

      setAutoRegTab: tab => {
        set(state => ({
          autoRegPage: { ...state.autoRegPage, activeTab: tab },
        }));
      },

      setAutoRegV2: enabled => {
        set(state => ({
          autoRegPage: { ...state.autoRegPage, useRegistrationV2: enabled },
        }));
      },

      setAutoRegRunning: running => {
        set(state => ({
          autoRegPage: { ...state.autoRegPage, isRunning: running },
        }));
      },

      setProviderEmailSettings: (provider, settings) => {
        set(state => ({
          autoRegPage: {
            ...state.autoRegPage,
            providerEmailSettings: {
              ...state.autoRegPage.providerEmailSettings,
              [provider]: {
                ...state.autoRegPage.providerEmailSettings[provider],
                ...settings,
              },
            },
          },
        }));
      },

      resetAutoRegPreferences: () => {
        set({ autoRegPage: defaultAutoRegPreferences });
      },

      // ============================================
      // Scenarios Page Actions
      // ============================================

      setScenariosViewMode: mode => {
        set(state => ({
          scenariosPage: { ...state.scenariosPage, viewMode: mode },
        }));
      },

      resetScenariosPreferences: () => {
        set({ scenariosPage: defaultScenariosPreferences });
      },

      // ============================================
      // Dashboard Actions
      // ============================================

      toggleDashboardPin: provider => {
        set(state => {
          const pinned = state.dashboard?.pinnedProviders ?? [];
          return {
            dashboard: {
              ...defaultDashboardPreferences,
              ...state.dashboard,
              pinnedProviders: pinned.includes(provider)
                ? pinned.filter(id => id !== provider)
                : [...pinned, provider],
            },
          };
        });
      },

      toggleDashboardSection: section => {
        set(state => {
          const collapsed = state.dashboard?.collapsedSections ?? [];
          return {
            dashboard: {
              ...defaultDashboardPreferences,
              ...state.dashboard,
              collapsedSections: collapsed.includes(section)
                ? collapsed.filter(id => id !== section)
                : [...collapsed, section],
            },
          };
        });
      },

      // ============================================
      // Provider Picker Actions
      // ============================================

      toggleProviderFavorite: provider => {
        set(state => {
          const current = state.providerPicker ?? defaultProviderPickerPreferences;
          const favorites = current.favorites.includes(provider)
            ? current.favorites.filter(id => id !== provider)
            : [...current.favorites, provider];
          return { providerPicker: { ...current, favorites } };
        });
      },

      pushProviderRecent: provider => {
        set(state => {
          const current = state.providerPicker ?? defaultProviderPickerPreferences;
          const recents = [provider, ...current.recents.filter(id => id !== provider)].slice(0, 5);
          return { providerPicker: { ...current, recents } };
        });
      },

      // ============================================
      // ============================================
      // Generic Component Preferences
      // ============================================

      componentPreferences: {},
      setComponentPreference: (key, value) =>
        set(state => ({
          componentPreferences: {
            ...state.componentPreferences,
            [key]: value,
          },
        })),
      getComponentPreference: <T,>(key: string, defaultValue: T): T => {
        const state = useUIPreferencesStore.getState();
        if (!(key in state.componentPreferences)) return defaultValue;
        return state.componentPreferences[key] as T;
      },

      // ============================================
      // Global Actions
      // ============================================

      resetAllPreferences: () => {
        set({
          activeRoute: '/',
          accountsPage: defaultAccountsPreferences,
          logsPage: defaultLogsPreferences,
          autoRegPage: defaultAutoRegPreferences,
          scenariosPage: defaultScenariosPreferences,
          dashboard: defaultDashboardPreferences,
          providerPicker: defaultProviderPickerPreferences,
          componentPreferences: {},
        });
      },
    }),
    {
      name: 'ui-preferences-storage',
      version: 7,
      migrate: (persistedState: unknown) => {
        const state = persistedState as Record<string, unknown>;
        if (state.accountsPage) {
          const accountsPage = state.accountsPage as Record<string, unknown>;
          if (accountsPage.tableVisibleColumns) {
            const cols = accountsPage.tableVisibleColumns as Record<string, boolean>;
            // Migrate old columns (proxy, tags) to new (apiKey)
            const { proxy: _proxy, tags: _tags, ...rest } = cols;
            accountsPage.tableVisibleColumns = {
              lastLogin: rest.lastLogin ?? true,
              apiKey: rest.apiKey ?? true,
              quota: rest.quota ?? true,
            };
          }
        }
        // v6: AutoReg "automation" tab removed (moved to Settings → Automation
        // and AI Hub → Rotation). Fall back to "identity" for legacy values.
        // v7: cockpit tabs renamed (engine→launch, sounds→notify, inbox removed).
        if (state.autoRegPage) {
          const autoRegPage = state.autoRegPage as Record<string, unknown>;
          const legacyTabs: Record<string, string> = {
            automation: 'all',
            engine: 'launch',
            sounds: 'notify',
            inbox: 'all',
          };
          const tab = autoRegPage.activeTab as string | undefined;
          if (tab && legacyTabs[tab]) {
            autoRegPage.activeTab = legacyTabs[tab];
          } else if (
            tab &&
            !['all', 'identity', 'browser', 'network', 'launch', 'notify'].includes(tab)
          ) {
            autoRegPage.activeTab = 'all';
          }
        }
        return state as unknown as UIPreferencesState;
      },
      partialize: state => ({
        activeRoute: state.activeRoute,
        accountsPage: state.accountsPage,
        logsPage: state.logsPage,
        autoRegPage: state.autoRegPage,
        scenariosPage: state.scenariosPage,
        dashboard: state.dashboard,
        providerPicker: state.providerPicker,
        componentPreferences: state.componentPreferences,
      }),
    }
  )
);

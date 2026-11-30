import { useState, useEffect, useCallback, useMemo } from 'react';
import { toast } from 'sonner';
import { getSettings, updateSettings, getRegistrationStatus } from '@/lib/backend';
import { t } from '@/lib/i18n';
import { useRegistrationStore } from '../../../stores/registration';
import { useAccountsStore } from '../../../stores/accounts';
import { useAuthStore } from '../../../stores/auth';
import { RegistrationStatus, SettingsData } from '../../../types/generated';

export interface AutomationConfig {
  autoReplenishEnabled: boolean;
  minActiveKiro: number;
  minActiveWindsurf: number;
  minActiveTrae: number;
  kiroRegStrategy: string;
  windsurfRegStrategy: string;
  traeRegStrategy: string;
}

const DEFAULT_CONFIG: AutomationConfig = {
  autoReplenishEnabled: false,
  minActiveKiro: 2,
  minActiveWindsurf: 2,
  minActiveTrae: 2,
  kiroRegStrategy: '33mail',
  windsurfRegStrategy: 'custom-domain',
  traeRegStrategy: 'standard',
};

export const strategyOptions = [
  { value: '33mail', labelKey: 'autoReg.strategyOptions.mail33' },
  { value: 'custom-domain', labelKey: 'autoReg.strategyOptions.customDomain' },
  { value: 'gmail', labelKey: 'autoReg.strategyOptions.gmail' },
  { value: 'standard', labelKey: 'autoReg.strategyOptions.standard' },
];

export function useAutomationTab() {
  const [regConfig, setRegConfig] = useState<AutomationConfig>(DEFAULT_CONFIG);
  const [isLoading, setIsLoading] = useState(true);
  const { addLog } = useRegistrationStore();
  const { accounts, fetchAccounts } = useAccountsStore();
  const [replenishmentStatus, setReplenishmentStatus] = useState<RegistrationStatus | null>(null);
  const [expandedProvider, setExpandedProvider] = useState<string | null>(null);
  const [allExpanded, setAllExpanded] = useState(false);

  const activeCounts = useMemo(
    () => ({
      kiro: accounts.filter(
        a => (a.provider === 'kiro' || a.provider === 'aws_builder_id') && a.status === 'active'
      ).length,
      windsurf: accounts.filter(a => a.provider === 'windsurf' && a.status === 'active').length,
      trae: accounts.filter(a => a.provider === 'trae' && a.status === 'active').length,
    }),
    [accounts]
  );

  const totalActive = activeCounts.kiro + activeCounts.windsurf + activeCounts.trae;
  const totalTarget =
    regConfig.minActiveKiro + regConfig.minActiveWindsurf + regConfig.minActiveTrae;

  useEffect(() => {
    let intervalId: ReturnType<typeof setInterval> | null = null;
    const checkStatus = async () => {
      try {
        const status = await getRegistrationStatus();
        setReplenishmentStatus(status);
        if (!status.isRunning && replenishmentStatus?.isRunning) fetchAccounts();
      } catch (err) {
        console.error(err);
      }
    };
    if (regConfig.autoReplenishEnabled) {
      checkStatus();
      intervalId = setInterval(checkStatus, 3000);
    }
    return () => {
      if (intervalId) clearInterval(intervalId);
    };
  }, [regConfig.autoReplenishEnabled, replenishmentStatus?.isRunning, fetchAccounts]);

  // get_settings / update_settings require section.settings — the parent
  // Automation page is only gated by section.automation.
  const hasPermission = useAuthStore(state => state.hasPermission);
  const canUseSettings = hasPermission('section.settings');

  const loadSettings = useCallback(async () => {
    if (!canUseSettings) {
      setIsLoading(false);
      return;
    }
    try {
      const settings = await getSettings();
      setRegConfig({
        autoReplenishEnabled: settings.autoReplenishEnabled === true,
        minActiveKiro: settings.minActiveKiro || 2,
        minActiveWindsurf: settings.minActiveWindsurf || 2,
        minActiveTrae: settings.minActiveTrae || 2,
        kiroRegStrategy: settings.kiroRegStrategy || '33mail',
        windsurfRegStrategy: settings.windsurfRegStrategy || 'custom-domain',
        traeRegStrategy: settings.traeRegStrategy || 'standard',
      });
    } catch (error) {
      console.error(error);
    } finally {
      setIsLoading(false);
    }
  }, [canUseSettings, hasPermission]);

  useEffect(() => {
    queueMicrotask(() => {
    loadSettings();
    });
  }, [loadSettings]);

  const handleRegUpdate = async (updates: Partial<AutomationConfig>) => {
    const prevConfig = regConfig;
    const newConfig = { ...regConfig, ...updates };
    setRegConfig(newConfig);
    if (!canUseSettings) return; // update_settings requires section.settings
    try {
      await updateSettings(newConfig as Partial<SettingsData>);
      addLog({ level: 'info', message: t('autoReg.automation.settingsUpdatedLog') });
    } catch (error) {
      // Roll back the optimistic update — otherwise the UI shows a value the
      // backend never persisted.
      setRegConfig(prevConfig);
      toast.error(error instanceof Error ? error.message : t('common.error'));
    }
  };

  const getProviderStatus = (id: string) => {
    const isRunning =
      replenishmentStatus?.isRunning && replenishmentStatus.provider?.toLowerCase() === id;
    if (isRunning) return 'ready' as const;
    const provider =
      id === 'kiro'
        ? activeCounts.kiro
        : id === 'windsurf'
          ? activeCounts.windsurf
          : activeCounts.trae;
    const target =
      id === 'kiro'
        ? regConfig.minActiveKiro
        : id === 'windsurf'
          ? regConfig.minActiveWindsurf
          : regConfig.minActiveTrae;
    return provider < target ? 'warning' : 'idle';
  };

  const toggleAll = useCallback(() => {
    setAllExpanded(prev => !prev);
  }, []);

  return {
    regConfig,
    replenishmentStatus,
    isLoading,
    activeCounts,
    totalActive,
    totalTarget,
    expandedProvider,
    allExpanded,
    setExpandedProvider,
    setAllExpanded,
    toggleAll,
    handleRegUpdate,
    getProviderStatus,
    loadSettings,
  };
}

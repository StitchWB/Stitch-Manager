import { useEffect, useState, useMemo, useRef } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';

import { type ConfigTab } from '../components/registration';
import { type ProviderName } from '../types/ui';
import { type LogVerbosity } from '../constants/logging';
import { t } from '../lib/i18n';

import { useRegistrationStore } from '../stores/registration';
import { useUIPreferencesStore } from '../stores/uiPreferences';
import { checkPythonAutoreg, getProviders, type ProviderInfo } from '../lib/backend';

import { useRegistrationFlow } from './AutoReg/hooks/useRegistrationFlow';
import { useEventListeners } from './AutoReg/hooks/useEventListeners';
import { useAddyioConnection } from './AutoReg/hooks/useAddyioConnection';
import { CommandCenter, ConsolePanel } from './AutoReg/components';
import { V0ReferralDonorPanel } from './AutoReg/components/V0ReferralDonorPanel';
import { getActivePythonJobId } from './AutoReg/services';
import {
  type PipelineStepOverride,
  loadEnabledOverrides,
  loadPauseOverrides,
  migrateLegacyOverrides,
  pipelineOverrideKey,
} from '../components/registration/PipelineStepConfigPanel';
import { PROVIDER_PIPELINES } from '../constants/providerPipelines';
import { useAccountsStore } from '../stores/accounts';
import { useUIState } from '../hooks/useUIState';
import {
  Button,
  EmptyState,
  GlassCard,
  Select,
  type IdentityConfig,
  type NetworkConfig,
} from '@/components/ui';
import { Package } from 'lucide-react';
import { createLogger } from '../lib/observability/logger';
const log = createLogger('AutoReg');

export function computeEmailDomain(imap: {
  strategy: string;
  emailGenerationDomain?: string;
  email?: string;
}): string {
  if (imap.strategy === 'gmail') return 'gmail.com';
  if (imap.strategy === 'cf-to-imap' && imap.emailGenerationDomain) return imap.emailGenerationDomain;
  return imap.email?.split('@')[1] || 'example.com';
}

/**
 * Identity config adapter for IdentitySystemCard.
 *
 * MUST map every pool-mode flag (icloud/outlookPool/domainPool): the card
 * computes its activeMode from these props, so a missing flag leaves the
 * mode button dead even though the store value flips correctly.
 */
export function buildIdentityConfig(config: {
  imap: import('../stores/registration/types').IMAPConfig;
  patterns: { emailCustomPrefix?: string };
}): IdentityConfig {
  return {
    strategy: config.imap.strategy,
    // Use imap.emailCustomPrefix first (loaded from DB), patterns as fallback
    emailPattern: config.imap.emailCustomPrefix || config.patterns.emailCustomPrefix || '',
    server: config.imap.server,
    port: config.imap.port,
    email: config.imap.email,
    password: config.imap.password,
    gmailBase: config.imap.gmailBase,
    gmailAlias: config.imap.gmailAlias,
    gmailAppPassword: config.imap.gmailAppPassword,
    addyioEnabled: config.imap.addyioEnabled,
    addyioApiToken: config.imap.addyioApiToken,
    addyioDomain: config.imap.addyioDomain,
    addyioAliasFormat: config.imap.addyioAliasFormat,
    addyioAutoDelete: config.imap.addyioAutoDelete,
    thirtyThreeMailEnabled: config.imap.thirtyThreeMailEnabled,
    thirtyThreeMailUsername: config.imap.thirtyThreeMailUsername,
    thirtyThreeMailDomain: config.imap.thirtyThreeMailDomain,
    mailtmEnabled: config.imap.mailtmEnabled,
    icloudEnabled: config.imap.icloudEnabled,
    outlookPoolEnabled: config.imap.outlookPoolEnabled,
    domainPoolEnabled: config.imap.domainPoolEnabled,
    emailGenerationDomain: config.imap.emailGenerationDomain,
  };
}

export default function AutoRegNext() {
  const location = useLocation();
  const navigate = useNavigate();

  // Provider plugins from the backend `get_providers` command.
  // Empty by default — each provider is a separate plugin installed from
  // the Marketplace. No hardcoded provider assumptions or fallbacks.
  const [providers, setProviders] = useState<ProviderInfo[]>([]);

  // Fetch installed-plugin providers on mount.
  useEffect(() => {
    let cancelled = false;
    getProviders()
      .then(result => {
        if (!cancelled) setProviders(result);
      })
      .catch(error => {
        log.error('Failed to load providers', { error });
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const {
    config,
    logs,
    successCount,
    failedCount,
    imapPasswordSet,
    gmailAppPasswordSet,
    saveStatus,
    activeProvider,
    logVerbosity,
    setIMAPConfig,
    addLog,
    clearLogs,
    setActiveProvider,
  } = useRegistrationStore();

  // Use stable store functions for callbacks that can be triggered after re-renders.
  // This prevents stale closures where a later re-render might reload old provider
  // and effectively "snap" the registration back to Kiro.
  // In practice the store facade can return new function references each render.
  // Resolve them from getState when wiring long-lived callbacks.
  const stableSetProvider = useMemo(() => useRegistrationStore.getState().setProvider, []);
  const stableSetIMAPConfig = useMemo(() => useRegistrationStore.getState().setIMAPConfig, []);
  const stableSetProxyConfig = useMemo(() => useRegistrationStore.getState().setProxyConfig, []);
  const stableSetAdvancedSettings = useMemo(
    () => useRegistrationStore.getState().setAdvancedSettings,
    []
  );
  const stableSetCount = useMemo(() => useRegistrationStore.getState().setCount, []);
  const stableSetLogVerbosity = useMemo(() => useRegistrationStore.getState().setLogVerbosity, []);

  // Use UI preferences for persistent state
  const { autoRegPage, setAutoRegTab, setAutoRegV2 } = useUIPreferencesStore();

  const [pythonAvailable, setPythonAvailable] = useState<boolean | null>(null);

  // v0_app referral donor: null = auto-pick, otherwise a pinned donor account id
  const [v0DonorId, setV0DonorId] = useState<string | null>(null);
  // v0_app custom referral link: overrides donor selection when non-empty
  const [v0CustomRefUrl, setV0CustomRefUrl] = useState<string>('');

  // Job tracking — read from global store so it survives page navigation
  const pipelineJobId = useRegistrationStore(state => state.pipelineJobId);
  const structuredProgress = useRegistrationStore(state => state.structuredProgress);
  const setPipelineJobId = useRegistrationStore(state => state.setPipelineJobId);
  const [showDebugLogs, setShowDebugLogs] = useUIState('autoreg-show-debug-logs', false, 'session');
  const [launchContext, setLaunchContext] = useUIState(
    'autoreg-launch-context',
    null as {
      source?: 'profile';
      profileAlias?: string;
      targetProvider?: string;
      awsBootstrapAccountId?: number;
      launchMode?: string;
      targetGroupId?: string;
    } | null,
    'session'
  );
  const [kiroBootstrapMode, setKiroBootstrapMode] = useUIState(
    'autoreg-kiro-bootstrap-mode',
    'existing_aws_session' as 'new_aws' | 'existing_aws_session',
    'session'
  );
  const [selectedAwsBootstrapAccountId, setSelectedAwsBootstrapAccountId] = useUIState(
    'autoreg-aws-bootstrap-account-id',
    null as number | null,
    'session'
  );
  // Target group for auto-share after registration
  const [targetGroupId, setTargetGroupId] = useUIState(
    'autoreg-target-group-id',
    '' as string,
    'session'
  );

  // Pipeline step overrides per provider (persisted per session)
  // All pauseAfter=false by default — user opts in to pauses explicitly
  const [pipelineStepOverrides, setPipelineStepOverrides] = useState<Record<string, PipelineStepOverride[]>>(
    () => {
      const enabledOverrides = migrateLegacyOverrides(loadEnabledOverrides());
      const pauseOverrides = migrateLegacyOverrides(loadPauseOverrides());

      const defaults: Record<string, PipelineStepOverride[]> = {};
      for (const [provider, pipelineConfig] of Object.entries(PROVIDER_PIPELINES)) {
        defaults[provider] = pipelineConfig.steps.map(step => ({ ...step }));
      }

      const result: Record<string, PipelineStepOverride[]> = {};
      for (const [provider, steps] of Object.entries(defaults)) {
        result[provider] = steps.map(step => ({
          ...step,
          enabled:
            enabledOverrides[pipelineOverrideKey(provider, step.id)] !== undefined
              ? enabledOverrides[pipelineOverrideKey(provider, step.id)]
              : step.enabled,
          pauseAfter:
            pauseOverrides[pipelineOverrideKey(provider, step.id)] !== undefined
              ? pauseOverrides[pipelineOverrideKey(provider, step.id)]
              : step.pauseAfter,
        }));
      }
      return result;
    }
  );

  const currentPipelineSteps = useMemo(
    () => pipelineStepOverrides[config.provider] || [],
    [pipelineStepOverrides, config.provider]
  );

  const { accounts: allAccounts, fetchAccounts: fetchAccountsForPicker } = useAccountsStore();

  // Use persisted preferences instead of local state
  const useRegistrationV2 = autoRegPage.useRegistrationV2;
  const activeTab = autoRegPage.activeTab;

  // Wrapper functions to update preferences
  const handleSetUseRegistrationV2 = (enabled: boolean) => {
    setAutoRegV2(enabled);
  };
  const handleSetActiveTab = (tab: ConfigTab) => {
    setAutoRegTab(tab);
  };

  // ── Left panel width (drag-resizable divider before the console) ────────
  const [leftWidth, setLeftWidth] = useState<number>(() => {
    try {
      const v = parseInt(localStorage.getItem('autoreg-left-width') || '', 10);
      return Number.isFinite(v) && v >= 320 && v <= 700 ? v : 400;
    } catch {
      return 400;
    }
  });
  const dragRef = useRef<{ startX: number; startW: number } | null>(null);
  const startResize = (e: React.MouseEvent) => {
    e.preventDefault();
    dragRef.current = { startX: e.clientX, startW: leftWidth };
    const move = (ev: MouseEvent) => {
      const d = dragRef.current;
      if (!d) return;
      setLeftWidth(Math.min(700, Math.max(320, d.startW + (ev.clientX - d.startX))));
    };
    const up = () => {
      dragRef.current = null;
      window.removeEventListener('mousemove', move);
      window.removeEventListener('mouseup', up);
      setLeftWidth(w => {
        try {
          localStorage.setItem('autoreg-left-width', String(w));
        } catch {
          // ignore
        }
        return w;
      });
    };
    window.addEventListener('mousemove', move);
    window.addEventListener('mouseup', up);
  };

  // Get email domain for pattern generation
  const emailDomain = useMemo(
    () => computeEmailDomain(config.imap),
    [config.imap]
  );

  // Check if mail configuration is ready
  const isMailReady = useMemo(() => {
    // Gmail strategy
    if (config.imap.strategy === 'gmail') {
      return !!(config.imap.gmailBase && (config.imap.gmailAppPassword || gmailAppPasswordSet));
    }
    // Addy.io strategy
    if (config.imap.addyioEnabled) {
      return !!(config.imap.addyioApiToken && config.imap.server && config.imap.email);
    }
    // 33mail strategy
    if (config.imap.thirtyThreeMailEnabled) {
      return !!(config.imap.thirtyThreeMailUsername && config.imap.server && config.imap.email);
    }
    // Mail.tm strategy - always ready (no configuration needed)
    if (config.imap.mailtmEnabled) {
      return true;
    }
    // Pool strategies - emails and inbox access are managed backend-side
    if (config.imap.icloudEnabled || config.imap.outlookPoolEnabled || config.imap.domainPoolEnabled) {
      return true;
    }
    // CF-to-IMAP strategy
    if (config.imap.strategy === 'cf-to-imap') {
      return !!(config.imap.emailGenerationDomain && config.imap.server && config.imap.email && (config.imap.password || imapPasswordSet));
    }
    // Custom domain strategy
    return !!(config.imap.server && config.imap.email && (config.imap.password || imapPasswordSet));
  }, [config.imap, imapPasswordSet, gmailAppPasswordSet]);

  // AWS doesn't require IMAP configuration (can work without email verification in some cases)
  const canStart = config.provider === 'aws' ? true : isMailReady;

  const isProfileLaunchForKiro =
    launchContext?.source === 'profile' &&
    (launchContext.targetProvider || config.provider) === 'kiro';

  const effectiveCanStart = useMemo(() => {
    if (!isProfileLaunchForKiro) return canStart;
    if (kiroBootstrapMode === 'existing_aws_session') {
      return selectedAwsBootstrapAccountId !== null;
    }
    return canStart;
  }, [isProfileLaunchForKiro, kiroBootstrapMode, selectedAwsBootstrapAccountId, canStart]);

  const startBlockHint = useMemo(() => {
    if (
      canStart &&
      isProfileLaunchForKiro &&
      kiroBootstrapMode === 'existing_aws_session' &&
      selectedAwsBootstrapAccountId === null
    ) {
      return 'Select an AWS bootstrap account for the profile launch';
    }
    return null;
  }, [canStart, isProfileLaunchForKiro, kiroBootstrapMode, selectedAwsBootstrapAccountId]);

  const awsBootstrapCandidates = useMemo(
    () => allAccounts.filter(a => a.provider === 'aws_builder_id' || a.provider === 'aws'),
    [allAccounts]
  );

  const selectedAwsBootstrapAccount = useMemo(
    () =>
      selectedAwsBootstrapAccountId != null
        ? awsBootstrapCandidates.find(a => a.id === selectedAwsBootstrapAccountId) || null
        : null,
    [selectedAwsBootstrapAccountId, awsBootstrapCandidates]
  );

  const hasSelectedAwsSessionPath = useMemo(
    () => !!selectedAwsBootstrapAccount?.browserProfilePath,
    [selectedAwsBootstrapAccount]
  );

  // Use custom hooks
  const { activeThreads, isStopping, handleStart, handleTestImap, handleStop } =
    useRegistrationFlow({
      config: {
        ...config,
        logVerbosity,
        v0ReferredById: v0DonorId,
        v0SignupUrl: v0CustomRefUrl.trim() || null,
      },
      emailDomain,
      useRegistrationV2,
      // Hard gate at the single start funnel: every start surface (LaunchPad,
      // MissionControlHUD, console) flows through handleStart, so gating here
      // with the EFFECTIVE value closes the bypass where the console path
      // could launch without a required bootstrap account.
      canStart: effectiveCanStart,
      startBlockHint,
      launchContext: targetGroupId
        ? { ...launchContext, targetGroupId }
        : (launchContext || undefined),
      pipelineStepOverrides: currentPipelineSteps,
    });

  useEventListeners({ launchContext });

  const isRunning = activeThreads > 0 || isStopping;

  useEffect(() => {
    if (!isRunning) {
      setPipelineJobId(null);
      return;
    }
    const interval = setInterval(() => {
      setPipelineJobId(getActivePythonJobId());
    }, 1000);
    return () => clearInterval(interval);
  }, [isRunning, setPipelineJobId]);

  const {
    addyioDomains,
    addyioAccountInfo,
    isTestingAddyio,
    addyioConnectionStatus,
    addyioConnectionMessage,
    handleTestAddyioConnection,
  } = useAddyioConnection({
    addyioApiToken: config.imap.addyioApiToken,
    addyioDomain: config.imap.addyioDomain,
    addyioDefaultRecipientId: config.imap.addyioDefaultRecipientId,
    onConfigUpdate: setIMAPConfig,
  });

  // Initialize on mount
  useEffect(() => {
    log.debug('useEffect: initializing, calling loadSettings');
    // NOTE: useRegistrationStore returns new function references on each render.
    // This effect must run only once; otherwise, it can repeatedly reload DB settings
    // and overwrite user edits (e.g. count snapping back to previous value).
    useRegistrationStore.getState().loadSettings();
    checkPythonAutoreg()
      .then(setPythonAvailable)
      .catch(() => setPythonAvailable(false));

    // Save settings when user leaves the page or switches tabs
    const handleBeforeUnload = () => {
      log.debug('beforeunload event fired');
      const settingsLoaded = useRegistrationStore.getState().settingsLoaded;
      if (settingsLoaded) {
        useRegistrationStore.getState().saveImmediately();
      }
    };

    const handleVisibilityChange = () => {
      if (document.visibilityState === 'hidden') {
        const settingsLoaded = useRegistrationStore.getState().settingsLoaded;
        if (settingsLoaded) {
          useRegistrationStore.getState().saveImmediately();
        }
      }
    };

    window.addEventListener('beforeunload', handleBeforeUnload);
    document.addEventListener('visibilitychange', handleVisibilityChange);

    return () => {
      window.removeEventListener('beforeunload', handleBeforeUnload);
      document.removeEventListener('visibilitychange', handleVisibilityChange);
    };
  }, []);

  useEffect(() => {
    if (
      launchContext?.source === 'profile' &&
      (config.provider === 'kiro' || launchContext.targetProvider === 'kiro')
    ) {
      void fetchAccountsForPicker();
    }
  }, [
    launchContext?.source,
    launchContext?.targetProvider,
    config.provider,
    fetchAccountsForPicker,
  ]);

  useEffect(() => {
    if (!launchContext?.profileAlias || selectedAwsBootstrapAccountId !== null) return;
    const profileAlias = launchContext.profileAlias.toLowerCase();
    const candidate = awsBootstrapCandidates.find(
      acc =>
        (acc.provider === 'aws_builder_id' || acc.provider === 'aws') &&
        acc.email.toLowerCase() === profileAlias
    );
    if (candidate) {
      setSelectedAwsBootstrapAccountId(candidate.id);
      setLaunchContext(prev => (prev ? { ...prev, awsBootstrapAccountId: candidate.id } : prev));
    }
  }, [launchContext?.profileAlias, selectedAwsBootstrapAccountId, awsBootstrapCandidates, setLaunchContext, setSelectedAwsBootstrapAccountId]);

  // Launch context: start from profile
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    const source = params.get('source');
    const profile = params.get('profile');
    const target = params.get('target');
    const preset = params.get('preset');
    const awsBootstrap = params.get('awsBootstrapAccountId');
    const parsedAwsBootstrap = awsBootstrap ? Number(awsBootstrap) : undefined;

    if (source === 'profile' && profile) {
      addLog({ level: 'info', message: `[Launch] AutoReg started from profile: ${profile}` });
      setLaunchContext({
        source: 'profile',
        profileAlias: profile,
        targetProvider: target || 'kiro',
        awsBootstrapAccountId: Number.isFinite(parsedAwsBootstrap as number)
          ? parsedAwsBootstrap
          : undefined,
        launchMode:
          preset === 'kiro_via_aws_session' ? 'kiro_oauth_only_existing_session' : undefined,
      });
      if (Number.isFinite(parsedAwsBootstrap as number)) {
        setSelectedAwsBootstrapAccountId(parsedAwsBootstrap as number);
      }
      setKiroBootstrapMode(
        preset === 'kiro_via_aws_session' || Number.isFinite(parsedAwsBootstrap as number)
          ? 'existing_aws_session'
          : 'new_aws'
      );

      if ((target || 'kiro') !== config.provider) {
        stableSetProvider((target || 'kiro') as ProviderName);
      }
    }
  }, [location.search, config.provider, stableSetProvider, addLog, setKiroBootstrapMode, setLaunchContext, setSelectedAwsBootstrapAccountId]);

  // Identity config adapter for IdentitySystemCard
  const identityConfig: IdentityConfig = buildIdentityConfig(config);

  // Network config adapter for NetworkCard
  const networkConfig: NetworkConfig = {
    enabled: config.proxy.enabled,
    url: config.proxy.url,
    username: config.proxy.username,
    password: config.proxy.password,
    type: config.proxy.type,
    list: config.proxy.list,
    rotationEnabled: config.proxy.rotationEnabled,
    ipPolicy: config.proxy.ipPolicy,
    ipReuseCount: config.proxy.ipReuseCount,
  };

  // Empty state: no provider plugins installed. Each provider is a separate
  // plugin — install plugins from the Marketplace to add registrations.
  if (providers.length === 0) {
    return (
      <div className="h-full flex items-center justify-center bg-vsc-bg p-6">
        <EmptyState
          icon={Package}
          title={t('autoReg.empty.title')}
          description={t('autoReg.empty.description')}
          action={
            <div className="flex gap-2">
              <Button
                variant="ghost"
                onClick={() => {
                  getProviders()
                    .then(result => setProviders(result))
                    .catch(error => {
                      log.error('Failed to load providers', { error });
                    });
                }}
              >
                {t('autoReg.empty.retry')}
              </Button>
              <Button onClick={() => navigate('/marketplace')}>
                {t('autoReg.empty.action')}
              </Button>
            </div>
          }
        />
      </div>
    );
  }

  return (
    <div className="h-full flex flex-col md:flex-row bg-vsc-bg">
      {launchContext?.source === 'profile' && (
        <div className="absolute top-3 left-1/2 -translate-x-1/2 z-overlay w-[min(960px,calc(100%-24px))]">
          <GlassCard className="p-3 border-cyan-500/20 bg-cyan-500/5">
            <div className="flex flex-wrap items-end gap-3 justify-between">
              <div className="min-w-[240px]">
                <div className="text-xs uppercase tracking-widest text-cyan-300/80">
                  {t('autoReg.launchContextTitle')}
                </div>
                <div className="text-sm text-white font-semibold mt-1 truncate">
                  {t('autoReg.launchContextProfile', { alias: launchContext.profileAlias ?? '' })}
                </div>
                <div className="text-xs text-slate-300 mt-1">
                  {t('autoReg.launchContextTarget', { provider: launchContext.targetProvider || config.provider })}
                </div>
              </div>

              {config.provider === 'kiro' && (
                <div className="flex flex-wrap items-end gap-3">
                  <div>
                    <div className="text-xs uppercase tracking-wide text-slate-400 mb-1">
                      {t('autoReg.awsBootstrap')}
                    </div>
                    <Select
                      value={kiroBootstrapMode}
                      onChange={e => {
                        const mode = e.target.value as 'new_aws' | 'existing_aws_session';
                        setKiroBootstrapMode(mode);
                        setLaunchContext(prev =>
                          prev
                            ? {
                              ...prev,
                              launchMode:
                                mode === 'existing_aws_session'
                                  ? 'kiro_oauth_only_existing_session'
                                  : 'kiro_full_register',
                            }
                            : prev
                        );
                      }}
                      className="h-9 py-1 text-xs min-w-[220px]"
                    >
                      <option value="existing_aws_session">{t('autoReg.awsBootstrapExistingSession')}</option>
                      <option value="new_aws">{t('autoReg.awsBootstrapNewAccount')}</option>
                    </Select>
                  </div>

                  {kiroBootstrapMode === 'existing_aws_session' && (
                    <div>
                      <div className="text-xs uppercase tracking-wide text-slate-400 mb-1">
                        {t('autoReg.awsAccount')}
                      </div>
                      <Select
                        value={selectedAwsBootstrapAccountId?.toString() ?? ''}
                        onChange={e => {
                          const val = e.target.value ? Number(e.target.value) : null;
                          setSelectedAwsBootstrapAccountId(val);
                          setLaunchContext(prev =>
                            prev
                              ? {
                                ...prev,
                                awsBootstrapAccountId: val ?? undefined,
                              }
                              : prev
                          );
                        }}
                        className="h-9 py-1 text-xs min-w-[260px]"
                      >
                        <option value="">{t('autoReg.selectAwsAccount')}</option>
                        {awsBootstrapCandidates.map(acc => (
                          <option key={acc.id} value={acc.id}>
                            #{acc.id} · {acc.email}
                          </option>
                        ))}
                      </Select>
                      {selectedAwsBootstrapAccountId === null && (
                        <div className="text-xs text-amber-300/90 mt-1">
                          {t('accounts.launchContextHintSelectAws')}
                        </div>
                      )}
                      {selectedAwsBootstrapAccountId !== null && !hasSelectedAwsSessionPath && (
                        <div className="text-[10px] text-amber-300/90 mt-1">
                          {t('accounts.launchContextHintNoAwsSessionPath')}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}

              <Button size="xs" variant="ghost" onClick={() => setLaunchContext(null)}>
                {t('autoReg.clearContext')}
              </Button>
            </div>
          </GlassCard>
        </div>
      )}

      {config.provider === 'v0_app' && (
        <div className="absolute bottom-3 right-3 z-overlay w-[320px] max-w-[calc(100%-24px)]">
          <V0ReferralDonorPanel
            value={v0DonorId}
            onChange={setV0DonorId}
            customUrl={v0CustomRefUrl}
            onCustomUrlChange={setV0CustomRefUrl}
            refreshKey={successCount}
          />
        </div>
      )}

      {/* Left Panel - Command Center */}
      <CommandCenter
        activeProvider={config.provider as ProviderName}
        onProviderChange={stableSetProvider}
        providers={providers}
        activeTab={activeTab}
        onTabChange={handleSetActiveTab}
        width={leftWidth}
        identityConfig={identityConfig}
        onIdentityConfigChange={stableSetIMAPConfig}
        onTestImap={handleTestImap}
        passwordSet={imapPasswordSet}
        gmailAppPasswordSet={gmailAppPasswordSet}
        onTestAddyio={handleTestAddyioConnection}
        isTestingAddyio={isTestingAddyio}
        addyioConnectionStatus={addyioConnectionStatus}
        addyioConnectionMessage={addyioConnectionMessage}
        addyioAccountInfo={addyioAccountInfo}
        addyioDomains={addyioDomains}
        useRegistrationV2={useRegistrationV2}
        onUseRegistrationV2Change={handleSetUseRegistrationV2}
        headless={config.advanced.headless}
        onHeadlessChange={headless => stableSetAdvancedSettings({ headless })}
        speedMultiplier={config.advanced.speedMultiplier}
        onSpeedMultiplierChange={speedMultiplier => stableSetAdvancedSettings({ speedMultiplier })}
        delayBetweenAccounts={config.advanced.delayBetweenAccounts}
        onDelayBetweenAccountsChange={delayBetweenAccounts =>
          stableSetAdvancedSettings({ delayBetweenAccounts })
        }
        logVerbosity={logVerbosity as LogVerbosity}
        onLogVerbosityChange={stableSetLogVerbosity}
        verificationCodeTimeout={config.advanced.verificationCodeTimeout}
        onVerificationCodeTimeoutChange={verificationCodeTimeout =>
          stableSetAdvancedSettings({ verificationCodeTimeout })
        }
        oauthCallbackTimeout={config.advanced.oauthCallbackTimeout}
        onOauthCallbackTimeoutChange={oauthCallbackTimeout =>
          stableSetAdvancedSettings({ oauthCallbackTimeout })
        }
        allowAccessWait={config.advanced.allowAccessWait}
        onAllowAccessWaitChange={allowAccessWait => stableSetAdvancedSettings({ allowAccessWait })}
        pageLoadTimeout={config.advanced.pageLoadTimeout}
        onPageLoadTimeoutChange={pageLoadTimeout => stableSetAdvancedSettings({ pageLoadTimeout })}
        elementWaitTimeout={config.advanced.elementWaitTimeout}
        onElementWaitTimeoutChange={elementWaitTimeout =>
          stableSetAdvancedSettings({ elementWaitTimeout })
        }
        imapPollInterval={config.advanced.imapPollInterval}
        onImapPollIntervalChange={imapPollInterval =>
          stableSetAdvancedSettings({ imapPollInterval })
        }
        passwordLength={config.advanced.passwordLength}
        onPasswordLengthChange={passwordLength => stableSetAdvancedSettings({ passwordLength })}
        realisticTyping={config.advanced.realisticTyping}
        onRealisticTypingChange={realisticTyping => stableSetAdvancedSettings({ realisticTyping })}
        humanDelays={config.advanced.humanDelays}
        onHumanDelaysChange={humanDelays => stableSetAdvancedSettings({ humanDelays })}
        screenshotsOnError={config.advanced.screenshotsOnError}
        onScreenshotsOnErrorChange={screenshotsOnError =>
          stableSetAdvancedSettings({ screenshotsOnError })
        }
        cardsText={config.advanced.cardsText || ''}
        onCardsTextChange={cardsText => useRegistrationStore.getState().setAdvancedSettings({ cardsText })}
        kiroPlan={config.advanced.kiroPlan || 'free'}
        onKiroPlanChange={(kiroPlan: string) => useRegistrationStore.getState().setAdvancedSettings({ kiroPlan })}
        browserEngine={config.advanced.browserEngine || 'cloakbrowser'}
        onBrowserEngineChange={(browserEngine: string) =>
          useRegistrationStore.getState().setAdvancedSettings({ browserEngine })
        }
        captchaSoundEnabled={config.advanced.captchaSoundEnabled}
        onCaptchaSoundEnabledChange={captchaSoundEnabled =>
          stableSetAdvancedSettings({ captchaSoundEnabled })
        }
        captchaSoundFile={config.advanced.captchaSoundFile}
        onCaptchaSoundFileChange={captchaSoundFile =>
          stableSetAdvancedSettings({ captchaSoundFile })
        }
        captchaTimeout={config.advanced.captchaTimeout}
        onCaptchaTimeoutChange={captchaTimeout => stableSetAdvancedSettings({ captchaTimeout })}
        networkConfig={networkConfig}
        onNetworkConfigChange={stableSetProxyConfig}
        pipelineSteps={currentPipelineSteps}
        onPipelineStepsChange={steps =>
          setPipelineStepOverrides(prev => ({ ...prev, [config.provider]: steps }))
        }
        count={config.count}
        onCountChange={stableSetCount}
        isRunning={activeThreads > 0 || isStopping}
        canStart={effectiveCanStart && !isStopping}
        pythonAvailable={pythonAvailable}
        onStart={handleStart}
        onStop={handleStop}
        jobId={pipelineJobId}
        targetGroupId={targetGroupId}
        onTargetGroupIdChange={setTargetGroupId}
        saveStatus={saveStatus}
        disabled={activeThreads > 0}
      />

      {/* Draggable divider: left panel ↔ console */}
      <div
        role="separator"
        aria-orientation="vertical"
        title={t('autoReg.dragToResize')}
        onMouseDown={startResize}
        className="group relative w-2 shrink-0 cursor-col-resize transition-colors"
      >
        <div className="absolute inset-y-0 left-1/2 w-px -translate-x-1/2 bg-white/[0.12] group-hover:bg-indigo-500/50 group-active:bg-indigo-500/70 transition-colors" />
      </div>

      {/* Right Panel - Console */}
      <ConsolePanel
        logs={logs}
        successCount={successCount}
        failedCount={failedCount}
        activeThreads={activeThreads}
        isRunning={activeThreads > 0}
        canStart={effectiveCanStart && !isStopping}
        activeProvider={activeProvider || undefined}
        onStart={handleStart}
        onClear={clearLogs}
        onProviderChange={provider => setActiveProvider(provider || '')}
        showDebug={showDebugLogs}
        onShowDebugChange={setShowDebugLogs}
        pipelineJobId={pipelineJobId}
        structuredProgress={structuredProgress}
        onConfigureMail={() => handleSetActiveTab('identity')}
      />
    </div>
  );
}
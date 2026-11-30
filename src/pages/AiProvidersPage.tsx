import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, ClipboardPaste, Pencil, RefreshCw, Server, Trash2, TriangleAlert, Zap } from 'lucide-react';
import { toast } from 'sonner';
import { useNavigate } from 'react-router-dom';

import Header from '../components/layout/Header';
import { Badge, Button, PageHeader, ButtonBase, EmptyState, StatusBadge, askConfirm } from '@/components/ui';
import { cn } from '@/lib/utils';
import { useAiGatewayStore } from '@/stores/aiGateway';
import {
  discoverModelsForEndpoint,
  importOpencodeProviders,
  legacyMigrationSummary,
  listCredentialModelAccess,
  listPublicModels,
  refreshEndpointQuota,
  testCredentialConnection,
} from '@/lib/backend/modules/aiGateway';
import type {
  CredentialModelAccess,
  CredentialProbeResult,
  UpstreamModel,
} from '@/lib/backend/modules/aiGateway';
import { PublicModelForm } from '@/components/ai-gateway/PublicModelForm';
import { useAiProvidersController } from './hooks/useAiProvidersController';
import { useUIState } from '@/hooks/useUIState';
import { useEffectiveAdmin } from '@/hooks/useEffectiveAdmin';
import { useLocalChatToken } from '../hooks/useLocalChatToken';
import { useAiHubCopy } from './hooks/useAiHubCopy';
import { ProxyStatusBar } from '@/components/ai-proxy/sections/ProxyStatusBar';
import { ProviderEndpointForm } from '@/components/ai-gateway/ProviderEndpointForm';
import { ProviderRoster } from '@/components/ai-hub/providers/ProviderRoster';
import { AddProviderMenu } from '@/components/ai-hub/providers/AddProviderMenu';
import { LegacyMigrationBanner } from '@/components/ai-hub/providers/LegacyMigrationBanner';
import { ProviderKeysTable } from '@/components/ai-hub/providers/ProviderKeysTable';
import { ProviderModelsPanel, type PublishedModelRef } from '@/components/ai-hub/providers/ProviderModelsPanel';
import { ProviderSettingsPanel } from '@/components/ai-hub/providers/ProviderSettingsPanel';
import { PasteKeysDialog } from '@/components/ai-hub/providers/PasteKeysDialog';
import { ProvidersOverview } from '@/components/ai-hub/providers/ProvidersOverview';
import {
  buildRosterItem,
  credentialsForEndpoint,
  isProblemStatus,
  modelsForEndpoint,
} from '@/components/ai-hub/providers/viewModel';
import { t } from '../lib/i18n';

type DetailTab = 'keys' | 'models' | 'settings';

async function runPool<T>(items: T[], limit: number, worker: (item: T) => Promise<void>): Promise<void> {
  let cursor = 0;
  const runners = Array.from({ length: Math.min(limit, items.length) }, async () => {
    while (cursor < items.length) {
      const index = cursor;
      cursor += 1;
      await worker(items[index]);
    }
  });
  await Promise.all(runners);
}

export default function AiProvidersPage() {
  const navigate = useNavigate();
  // legacy migration + opencode import commands are admin_only — hide the
  // banner/actions for non-admin sessions instead of serving 403s.
  const isAdmin = useEffectiveAdmin();
  const clientApiKey = useLocalChatToken();
  const controller = useAiProvidersController('providers');
  const {
    proxyStatus,
    proxySettings,
    proxyBusy,
    proxySaving,
    refreshProxyInfo,
    handleStartStopProxy,
  } = controller;
  const handleCopy = useAiHubCopy();

  const endpoints = useAiGatewayStore(state => state.endpoints);
  const credentials = useAiGatewayStore(state => state.credentials);
  const upstreamModels = useAiGatewayStore(state => state.upstreamModels);
  const loading = useAiGatewayStore(state => state.loading);
  const fetchEndpoints = useAiGatewayStore(state => state.fetchEndpoints);
  const fetchCredentials = useAiGatewayStore(state => state.fetchCredentials);
  const fetchUpstreamModels = useAiGatewayStore(state => state.fetchUpstreamModels);
  const updateEndpoint = useAiGatewayStore(state => state.updateEndpoint);
  const deleteEndpoint = useAiGatewayStore(state => state.deleteEndpoint);
  const updateCredential = useAiGatewayStore(state => state.updateCredential);
  const deleteCredential = useAiGatewayStore(state => state.deleteCredential);
  const createUpstreamModel = useAiGatewayStore(state => state.createUpstreamModel);
  const migrateLegacyData = useAiGatewayStore(state => state.migrateLegacyData);

  const [selectedId, setSelectedId] = useUIState<string | null>('ai-providers-selected', null, 'session');
  const [search, setSearch] = useUIState('ai-providers-search', '', 'session');
  const [tab, setTab] = useUIState<DetailTab>('ai-providers-tab', 'keys', 'session');
  const [keyBusy, setKeyBusy] = useState(false);
  const [keyTestResults, setKeyTestResults] = useState<Record<string, CredentialProbeResult>>({});
  const [refreshingProvider, setRefreshingProvider] = useState(false);
  const [discovering, setDiscovering] = useState(false);
  const [discoveryError, setDiscoveryError] = useState<string | null>(null);
  const [migrating, setMigrating] = useState(false);
  const [legacyCount, setLegacyCount] = useState(0);
  const [editEndpointOpen, setEditEndpointOpen] = useState(false);
  const [pasteMode, setPasteMode] = useState<'closed' | 'new' | 'scoped'>('closed');
  const [exposeModel, setExposeModel] = useState<UpstreamModel | null>(null);
  const [published, setPublished] = useState<Record<string, PublishedModelRef>>({});
  const [modelAccess, setModelAccess] = useState<CredentialModelAccess[]>([]);
  const autoDiscovered = useRef<Set<string>>(new Set());

  const loadPublished = useCallback(async () => {
    try {
      const publicModels = await listPublicModels();
      const map: Record<string, PublishedModelRef> = {};
      for (const publicModel of publicModels) {
        for (const target of publicModel.routeTargets ?? []) {
          map[target.upstreamModelId] = {
            publicModelId: publicModel.id,
            enabled: publicModel.enabled && target.enabled,
          };
        }
      }
      setPublished(map);
    } catch {
      setPublished({});
    }
  }, []);

  const loadModelAccess = useCallback(async () => {
    try {
      setModelAccess(await listCredentialModelAccess());
    } catch {
      setModelAccess([]);
    }
  }, []);

  useEffect(() => {
    void fetchEndpoints();
    void fetchCredentials();
    void fetchUpstreamModels();
    queueMicrotask(() => {
      void loadPublished();
    });
    if (isAdmin) {
      legacyMigrationSummary()
        .then(summary => setLegacyCount(summary.total))
        .catch(() => setLegacyCount(0));
    }
  }, [fetchEndpoints, fetchCredentials, fetchUpstreamModels, loadPublished, isAdmin]);

  // Access rows are not in the store; the catalog events (models_changed /
  // state_changed) rewrite credentials/upstreamModels, so keying this effect
  // on those slices keeps the roster's model-access health in sync.
  useEffect(() => {
    queueMicrotask(() => {
      void loadModelAccess();
    });
  }, [loadModelAccess, credentials, upstreamModels]);

  const rosterItems = useMemo(
    () => endpoints.map(endpoint => buildRosterItem(endpoint, credentials, upstreamModels, modelAccess)),
    [endpoints, credentials, upstreamModels, modelAccess]
  );

  const filteredItems = useMemo(() => {
    const query = search.trim().toLowerCase();
    if (!query) return rosterItems;
    return rosterItems.filter(
      item =>
        item.endpoint.name.toLowerCase().includes(query) ||
        item.endpoint.baseUrl.toLowerCase().includes(query)
    );
  }, [rosterItems, search]);

  const selectedEndpoint = useMemo(
    () => endpoints.find(endpoint => endpoint.id === selectedId) ?? null,
    [endpoints, selectedId]
  );
  const selectedCredentials = useMemo(
    () => (selectedEndpoint ? credentialsForEndpoint(credentials, selectedEndpoint.id) : []),
    [credentials, selectedEndpoint]
  );
  const selectedModels = useMemo(
    () => (selectedEndpoint ? modelsForEndpoint(upstreamModels, selectedEndpoint.id) : []),
    [upstreamModels, selectedEndpoint]
  );
  const selectedActiveCount = useMemo(
    () =>
      selectedCredentials.filter(
        credential => credential.enabled && credential.runtimeStatus === 'active'
      ).length,
    [selectedCredentials]
  );
  const selectedFailingCount = useMemo(
    () =>
      selectedCredentials.filter(
        credential => credential.enabled && isProblemStatus(credential.runtimeStatus)
      ).length,
    [selectedCredentials]
  );
  const selectedInvalidAddress = useMemo(() => {
    if (!selectedEndpoint) return false;
    const url = selectedEndpoint.baseUrl;
    try {
      return new URL(url).hostname.endsWith('.invalid');
    } catch {
      return url.trim().toLowerCase().endsWith('.invalid');
    }
  }, [selectedEndpoint]);

  const handleTestSelected = useCallback(
    async (ids: string[]) => {
      if (ids.length === 0) return;
      setKeyBusy(true);
      const results: Record<string, CredentialProbeResult> = {};
      let okCount = 0;
      try {
        await runPool(ids, 4, async id => {
          try {
            const report = await testCredentialConnection(id);
            results[id] = report;
            if (report.success) okCount += 1;
          } catch (error) {
            results[id] = {
              success: false,
              error: error instanceof Error ? error.message : String(error),
            };
          }
        });
        setKeyTestResults(results);
        if (okCount === ids.length) {
          toast.success(t('aiHub.providersPage.testSelectedSuccess', { count: ids.length }));
        } else {
          toast.error(
            t('aiHub.providersPage.discoverySomeFailed', { ok: okCount, total: ids.length })
          );
        }
      } finally {
        setKeyBusy(false);
        await fetchCredentials();
      }
    },
    [fetchCredentials]
  );

  const handleRefreshQuotaSelected = useCallback(
    async (ids: string[]) => {
      if (ids.length === 0 || !selectedEndpoint) return;
      setKeyBusy(true);
      let checkedTotal = 0;
      let suspendedTotal = 0;
      try {
        await runPool(ids, 4, async id => {
          const report = await refreshEndpointQuota({ credentialId: id });
          checkedTotal += report.checked;
          suspendedTotal += report.suspended;
        });
        toast.success(
          t('aiHub.providersPage.refreshQuotaDone', {
            checked: checkedTotal,
            suspended: suspendedTotal,
          })
        );
      } catch (error) {
        toast.error(error instanceof Error ? error.message : String(error));
      } finally {
        setKeyBusy(false);
        await fetchCredentials(selectedEndpoint.id);
      }
    },
    [selectedEndpoint, fetchCredentials]
  );

  const handleToggleCredential = useCallback(
    async (id: string, enabled: boolean) => {
      try {
        await updateCredential({ id, enabled });
      } catch (error) {
        toast.error(error instanceof Error ? error.message : String(error));
      }
    },
    [updateCredential]
  );

  const handleDeleteSelected = useCallback(
    async (ids: string[]) => {
      if (ids.length === 0) return;
      const ok = await askConfirm({
        title: t('common.delete'),
        message: t('aiHub.providersPage.deleteSelected'),
        confirmText: t('common.delete'),
        cancelText: t('common.cancel'),
        variant: 'danger',
      });
      if (!ok) return;
      setKeyBusy(true);
      try {
        await runPool(ids, 8, async id => {
          await deleteCredential(id);
        });
      } catch (error) {
        toast.error(error instanceof Error ? error.message : String(error));
      } finally {
        setKeyBusy(false);
      }
    },
    [deleteCredential]
  );

  const handleSaveSettings = useCallback(
    async (patch: { name: string; baseUrl: string; enabled: boolean }) => {
      if (!selectedEndpoint) return;
      try {
        await updateEndpoint({ id: selectedEndpoint.id, ...patch });
        toast.success(t('aiHub.providersPage.savedLabel'));
      } catch {
        toast.error(t('aiHub.providersPage.saveFailedLabel'));
      }
    },
    [selectedEndpoint, updateEndpoint]
  );

  const handleRefreshProvider = useCallback(async () => {
    if (!selectedEndpoint) return;
    setRefreshingProvider(true);
    try {
      try {
        const quotaReport = await refreshEndpointQuota({ endpointId: selectedEndpoint.id });
        if (quotaReport.checked > 0) {
          toast.success(
            t('aiHub.providersPage.refreshQuotaDone', {
              checked: quotaReport.checked,
              suspended: quotaReport.suspended,
            })
          );
        }
      } catch {
        // Quota refresh is best-effort; the catalog refetch below still runs.
      }
      await Promise.all([
        fetchEndpoints(),
        fetchCredentials(selectedEndpoint.id),
        fetchUpstreamModels(selectedEndpoint.id),
        loadPublished(),
        loadModelAccess(),
      ]);
      toast.success(t('aiHub.providersPage.refreshDone'));
    } catch (error) {
      toast.error(error instanceof Error ? error.message : String(error));
    } finally {
      setRefreshingProvider(false);
    }
  }, [selectedEndpoint, fetchEndpoints, fetchCredentials, fetchUpstreamModels, loadPublished, loadModelAccess]);

  const handleDeleteEndpoint = useCallback(async () => {
    if (!selectedEndpoint) return;
    const ok = await askConfirm({
      title: t('aiHub.providersPage.deleteEndpoint'),
      message: t('aiHub.providersPage.deleteEndpointConfirm'),
      confirmText: t('common.delete'),
      cancelText: t('common.cancel'),
      variant: 'danger',
    });
    if (!ok) return;
    try {
      await deleteEndpoint(selectedEndpoint.id);
      setSelectedId(null);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : String(error));
    }
  }, [selectedEndpoint, deleteEndpoint]);

  const handleDiscover = useCallback(async () => {
    if (!selectedEndpoint) return;
    setDiscovering(true);
    setDiscoveryError(null);
    try {
      const outcome = await discoverModelsForEndpoint(selectedEndpoint.id);
      await fetchUpstreamModels(selectedEndpoint.id);
      const checked = outcome.credentials_checked ?? 0;
      const failed = outcome.credentials_failed ?? 0;
      if (failed > 0 && checked > 0) {
        toast.error(
          t('aiHub.providersPage.discoverySomeFailed', { ok: checked - failed, total: checked })
        );
      } else {
        toast.success(t('aiHub.providersPage.discoveredCount', { count: outcome.models_count }));
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      setDiscoveryError(message);
      toast.error(message);
    } finally {
      setDiscovering(false);
    }
  }, [selectedEndpoint, fetchUpstreamModels]);

  const handleMigrate = useCallback(async () => {
    if (!isAdmin) return; // migrate_ai_gateway_legacy_data is admin_only
    setMigrating(true);
    try {
      const report = await migrateLegacyData();
      await Promise.all([fetchEndpoints(), fetchCredentials(), fetchUpstreamModels()]);
      toast.success(`${t('aiHub.providersPage.legacyDone')} · +${report.endpoints_created}/${report.credentials_created}`);
    } catch {
      toast.error(t('aiHub.providersPage.legacyFailed'));
    } finally {
      setMigrating(false);
    }
  }, [migrateLegacyData, fetchEndpoints, fetchCredentials, fetchUpstreamModels, isAdmin]);

  const handleImportOpencode = useCallback(async () => {
    if (!isAdmin) return; // import_opencode_providers is admin_only
    try {
      const report = await importOpencodeProviders();
      await Promise.all([fetchEndpoints(), fetchCredentials(), fetchUpstreamModels()]);
      toast.success(`${t('aiHub.providersPage.importOpencode')} · ${report.imported.length}`);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : String(error));
    }
  }, [fetchEndpoints, fetchCredentials, fetchUpstreamModels, isAdmin]);

  const handleKeysAdded = useCallback((endpointIds: string[]) => {
    if (endpointIds.length === 0) return;
    setSelectedId(endpointIds[0]);
    for (const endpointId of endpointIds) {
      // Mark first so the selection effect does not start a duplicate sweep.
      autoDiscovered.current.add(endpointId);
      void discoverModelsForEndpoint(endpointId)
        .then(outcome => {
          void fetchUpstreamModels(endpointId);
          const count = outcome.models_count ?? 0;
          if (count > 0) {
            toast.success(t('aiHub.providersPage.discoveredCount', { count }));
          }
        })
        .catch(error => {
          toast.error(error instanceof Error ? error.message : String(error));
        });
    }
  }, [fetchUpstreamModels]);

  useEffect(() => {
    if (!selectedEndpoint || !selectedEndpoint.enabled) return;
    if (selectedModels.length > 0 || discovering) return;
    if (autoDiscovered.current.has(selectedEndpoint.id)) return;
    autoDiscovered.current.add(selectedEndpoint.id);
    setDiscovering(true);
    discoverModelsForEndpoint(selectedEndpoint.id)
      .then(() => fetchUpstreamModels(selectedEndpoint.id))
      .catch(error => {
        setDiscoveryError(error instanceof Error ? error.message : String(error));
      })
      .finally(() => setDiscovering(false));
  }, [selectedEndpoint, selectedModels.length, discovering, fetchUpstreamModels]);

  const openAddConnection = useCallback(() => setPasteMode('new'), []);

  const handleAddModel = useCallback(
    async (modelId: string): Promise<boolean> => {
      if (!selectedEndpoint) return false;
      try {
        await createUpstreamModel({
          providerEndpointId: selectedEndpoint.id,
          upstreamModelId: modelId,
          discoverySource: 'manual',
        });
        await fetchUpstreamModels(selectedEndpoint.id);
        toast.success(t('aiHub.providersPage.modelAdded'));
        return true;
      } catch (error) {
        toast.error(error instanceof Error ? error.message : String(error));
        return false;
      }
    },
    [selectedEndpoint, createUpstreamModel, fetchUpstreamModels]
  );

  const handleSelectProvider = useCallback((id: string) => {
    setDiscoveryError(null);
    setSelectedId(prev => (prev === id ? null : id));
  }, []);

  const tabs: Array<{ id: DetailTab; label: string }> = [
    { id: 'keys', label: t('aiHub.providersPage.tabKeys') },
    { id: 'models', label: t('aiHub.providersPage.tabModels') },
    { id: 'settings', label: t('aiHub.providersPage.tabSettings') },
  ];

  return (
    <div className="flex h-full flex-col overflow-hidden bg-void-base">
      <Header title={t('sidebar.aiHub')} icon={<Zap size={18} />} />

      <PageHeader
        eyebrow={t('sidebar.aiHub')}
        title={t('aiHub.sections.providers.title')}
        description={t('aiHub.sections.providers.subtitle')}
        actions={
          <AddProviderMenu
            busy={loading.endpoints}
            onAddConnection={openAddConnection}
            onImportOpencode={() => void handleImportOpencode()}
            onImportPackage={() => navigate('/ai/integrations?transfer=import')}
          />
        }
      />

      <div className="shrink-0 px-4 pt-3 md:px-6">
        <ProxyStatusBar
          compact
          proxyStatus={proxyStatus}
          proxySettings={proxySettings}
          clientApiKey={clientApiKey}
          proxyBusy={proxyBusy}
          proxySaving={proxySaving}
          onStartStopProxy={handleStartStopProxy}
          onRefreshProxyInfo={refreshProxyInfo}
          onCopy={handleCopy}
        />
      </div>

      {!loading.endpoints && endpoints.length === 0 && legacyCount > 0 && (
        <div className="shrink-0 px-4 pt-2 md:px-6">
          <LegacyMigrationBanner
            visible
            busy={migrating}
            onMigrate={() => void handleMigrate()}
          />
        </div>
      )}

      <div className="flex min-h-0 flex-1 gap-4 p-4 md:p-6">
        {endpoints.length === 0 && !loading.endpoints ? (
          <div className="flex flex-1 items-center justify-center rounded-xl border border-white/[0.08] bg-white/[0.03]">
            <EmptyState
              icon={Server}
              title={t('aiHub.providersPage.rosterEmpty')}
              description={t('aiHub.providersPage.rosterEmptyHint')}
              action={
                <div className="flex items-center gap-2">
                  <Button
                    variant="primary"
                    size="sm"
                    leftIcon={<ClipboardPaste size={14} />}
                    onClick={openAddConnection}
                  >
                    {t('aiHub.providersPage.addConnection')}
                  </Button>
                </div>
              }
            />
          </div>
        ) : (
          <>
            <div
              className={cn(
                'w-full shrink-0 md:w-[260px]',
                // Drill-down below md: the flex row would push the detail
                // pane offscreen, so selection hides the roster (the detail
                // header has a back affordance via setSelectedId(null)).
                selectedEndpoint && 'hidden md:block'
              )}
            >
              <ProviderRoster
                items={filteredItems}
                allItems={rosterItems}
                selectedId={selectedId}
                search={search}
                loading={loading.endpoints}
                onSearchChange={setSearch}
                onSelect={handleSelectProvider}
                onAddProvider={openAddConnection}
              />
            </div>

            <div
              className={cn(
                'min-h-0 min-w-0 flex-1 flex-col rounded-xl border',
                selectedEndpoint
                  ? 'border-white/[0.06] bg-white/[0.02] flex'
                  : 'border-white/[0.08] bg-white/[0.03] hidden md:flex'
              )}
            >
              {selectedEndpoint ? (
                <>
                  <div className="flex flex-wrap items-center gap-3 border-b border-white/[0.06] px-4 py-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <ButtonBase
                          type="button"
                          onClick={() => setSelectedId(null)}
                          className="rounded-md p-1.5 text-slate-400 transition-colors hover:bg-white/[0.04] hover:text-slate-200"
                          aria-label={t('aiHub.providersPage.overview.title')}
                        >
                          <ArrowLeft size={14} />
                        </ButtonBase>
                        <h2 className="truncate text-sm font-semibold text-white">{selectedEndpoint.name}</h2>
                        <StatusBadge
                          status={selectedEndpoint.enabled ? 'active' : 'inactive'}
                          withDot
                          size="sm"
                        />
                        <span className="flex items-center gap-3">
                          <span className="flex items-center gap-1.5 text-xs tabular-nums text-slate-300">
                            <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                            {selectedActiveCount} {t('aiHub.providersPage.detail.activeChip')}
                          </span>
                          {selectedFailingCount > 0 && (
                            <span className="flex items-center gap-1.5 text-xs tabular-nums text-amber-300">
                              <span className="h-1.5 w-1.5 rounded-full bg-amber-400" />
                              {selectedFailingCount} {t('aiHub.providersPage.detail.failingChip')}
                            </span>
                          )}
                          <span className="flex items-center gap-1.5 text-xs tabular-nums text-slate-300">
                            <span className="h-1.5 w-1.5 rounded-full bg-indigo-400" />
                            {selectedModels.length} {t('aiHub.providersPage.detail.modelsChip')}
                          </span>
                        </span>
                      </div>
                      <div className="mt-1 truncate font-mono text-[11px] text-slate-500">
                        {selectedEndpoint.baseUrl} · {selectedEndpoint.adapterType}
                      </div>
                      {selectedInvalidAddress && (
                        <div className="mt-1 flex items-center gap-1.5 text-xs text-amber-300">
                          <TriangleAlert size={12} className="shrink-0" />
                          {t('aiHub.providersPage.invalidAddressFlag')}
                        </div>
                      )}
                    </div>
                    <div className="ml-auto flex shrink-0 items-center gap-1.5">
                      <Button
                        variant="secondary"
                        size="xs"
                        data-testid="provider-refresh"
                        isLoading={refreshingProvider}
                        disabled={refreshingProvider}
                        leftIcon={<RefreshCw size={12} className={refreshingProvider ? 'animate-spin' : undefined} />}
                        onClick={() => void handleRefreshProvider()}
                        title={t('aiHub.providersPage.refresh')}
                      >
                        {t('aiHub.providersPage.refresh')}
                      </Button>
                      <ButtonBase
                        type="button"
                        onClick={() => setEditEndpointOpen(true)}
                        className="rounded-md p-1.5 text-slate-400 transition-colors hover:bg-white/[0.04] hover:text-slate-200"
                        aria-label={t('aiHub.providersPage.edit')}
                      >
                        <Pencil size={14} />
                      </ButtonBase>
                      <ButtonBase
                        type="button"
                        onClick={() => void handleDeleteEndpoint()}
                        className="rounded-md p-1.5 text-slate-400 transition-colors hover:bg-red-500/10 hover:text-red-300"
                        aria-label={t('aiHub.providersPage.deleteEndpoint')}
                      >
                        <Trash2 size={14} />
                      </ButtonBase>
                    </div>
                  </div>

                  <div className="flex items-center gap-1 border-b border-white/[0.06] px-3 py-2">
                    {tabs.map(item => {
                      const active = tab === item.id;
                      const count =
                        item.id === 'keys'
                          ? selectedCredentials.length
                          : item.id === 'models'
                            ? selectedModels.length
                            : null;
                      return (
                        <ButtonBase
                          key={item.id}
                          type="button"
                          onClick={() => setTab(item.id)}
                          aria-current={active ? 'true' : undefined}
                          className={
                            active
                              ? 'inline-flex items-center gap-1.5 rounded-md bg-indigo-500/12 px-3 py-1.5 text-xs font-medium text-white ring-1 ring-inset ring-indigo-400/20'
                              : 'inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium text-slate-400 transition-colors hover:bg-white/[0.04] hover:text-slate-200'
                          }
                        >
                          <span>{item.label}</span>
                          {count !== null && (
                            <Badge size="sm" variant="slate" className="tabular-nums">
                              {count}
                            </Badge>
                          )}
                        </ButtonBase>
                      );
                    })}
                  </div>

                  <div className="min-h-0 flex-1 overflow-hidden p-4">
                    {tab === 'keys' && (
                      <ProviderKeysTable
                        credentials={selectedCredentials}
                        loading={loading.credentials}
                        busy={keyBusy}
                        testResults={keyTestResults}
                        onAddKeys={() => setPasteMode('scoped')}
                        onTestSelected={handleTestSelected}
                        onRefreshQuotaSelected={handleRefreshQuotaSelected}
                        onToggleEnabled={(id, enabled) => void handleToggleCredential(id, enabled)}
                        onDeleteSelected={handleDeleteSelected}
                      />
                    )}
                    {tab === 'models' && (
                      <ProviderModelsPanel
                        endpointId={selectedEndpoint?.id}
                        busy={false}
                        discovering={discovering}
                        error={discoveryError}
                        onDiscover={() => void handleDiscover()}
                        onAddModel={modelId => handleAddModel(modelId)}
                        onExposeModel={setExposeModel}
                        published={published}
                        onPublishedChange={() => void loadPublished()}
                      />
                    )}
                    {tab === 'settings' && (
                      <ProviderSettingsPanel
                        endpoint={selectedEndpoint}
                        busy={loading.endpoints}
                        onSave={patch => void handleSaveSettings(patch)}
                        onDelete={() => void handleDeleteEndpoint()}
                      />
                    )}
                  </div>
                </>
              ) : (
                <ProvidersOverview
                  items={rosterItems}
                  onSelectProvider={setSelectedId}
                  onAddConnection={openAddConnection}
                  onImportOpencode={() => void handleImportOpencode()}
                  onOpenRouting={() => navigate('/ai/routing?tab=models')}
                />
              )}
            </div>
          </>
        )}
      </div>

      {editEndpointOpen && selectedEndpoint && (
        <ProviderEndpointForm
          endpoint={selectedEndpoint}
          open={editEndpointOpen}
          onClose={() => setEditEndpointOpen(false)}
        />
      )}

      <PasteKeysDialog
        open={pasteMode !== 'closed'}
        endpoint={pasteMode === 'scoped' ? selectedEndpoint : null}
        onClose={() => setPasteMode('closed')}
        onAdded={handleKeysAdded}
      />

      {exposeModel && (
        <PublicModelForm
          key={exposeModel.id}
          open
          prefill={{ id: exposeModel.upstreamModelId, upstreamModelId: exposeModel.id }}
          onClose={() => setExposeModel(null)}
          onCreated={() => void loadPublished()}
        />
      )}
    </div>
  );
}
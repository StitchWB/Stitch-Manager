import { useCallback, useEffect, useState } from 'react';
import { Check, Copy, Download, FileJson, Gauge, Terminal, Upload, Zap } from 'lucide-react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';

import { AiTransferModal } from '@/components/ai-proxy/modals/AiTransferModal';
import { VellyConnectionCard } from '@/components/ai-proxy/VellyConnectionCard';
import Header from '@/components/layout/Header';
import { Button, GlassCard, Input, PageHeader, StatusBadge } from '@/components/ui';
import { askConfirm } from '@/components/ui/ConfirmDialogHost';
import { API_BASE_URL } from '@/lib/backend/core/invoke';
import { getLocalChatToken } from '@/lib/backend/modules/aiProxy';
import { modelSyncStatus } from '@/lib/backend/modules/modelSync';
import { t } from '@/lib/i18n';
import { useAppStore } from '@/stores/app';
import { useAiProvidersController } from './hooks/useAiProvidersController';

function fallbackGatewayBaseUrl(): string {
  try {
    return new URL(`${API_BASE_URL}/v1`, window.location.origin).href;
  } catch {
    return `${API_BASE_URL}/v1`;
  }
}

interface AiIntegrationsProps {
  baseUrl?: string;
  clientApiKey?: string;
}

export function AiIntegrations({ baseUrl: baseUrlOverride, clientApiKey }: AiIntegrationsProps) {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  // Subscribing to language keeps t() output in sync on locale switch.
  useAppStore(state => state.language);
  const [copied, setCopied] = useState<'url' | 'key' | null>(null);
  const [localToken, setLocalToken] = useState('');
  const [gatewayBaseUrl, setGatewayBaseUrl] = useState(() => fallbackGatewayBaseUrl());
  const [gatewayRunning, setGatewayRunning] = useState(true);
  const [transferMode, setTransferMode] = useState<'import' | 'export' | null>(null);
  const controller = useAiProvidersController();

  useEffect(() => {
    const transfer = searchParams.get('transfer');
    if (transfer === 'import' || transfer === 'export') {
      setTransferMode(transfer);
      setSearchParams({}, { replace: true });
    }
  }, [searchParams, setSearchParams]);

  useEffect(() => {
    let disposed = false;
    getLocalChatToken()
      .then(token => {
        if (!disposed) setLocalToken(token);
      })
      .catch(() => {
        if (!disposed) setLocalToken('');
      });
    modelSyncStatus()
      .then(status => {
        if (disposed) return;
        if (typeof status.baseUrl === 'string' && status.baseUrl.trim()) {
          setGatewayBaseUrl(status.baseUrl.trim());
        }
        setGatewayRunning(status.gatewayRunning !== false);
      })
      .catch(() => {
        if (!disposed) setGatewayRunning(true);
      });
    return () => {
      disposed = true;
    };
  }, []);

  const {
    authScan,
    authScanLoading,
    importPayload,
    setImportPayload,
    importValidation,
    importLoading,
    scanAuthFiles,
    handlePrepareImportFromScan,
    handleImportPayload,
    handleImportAllFromScan,
    exportFormat,
    setExportFormat,
    exportIncludeSecrets,
    setExportIncludeSecrets,
    exportPayload,
    exportLoading,
    handleGenerateExport,
    downloadText,
    buildExportFileName,
    effectiveExportIncludeSecrets,
  } = controller;

  const baseUrl = baseUrlOverride ?? gatewayBaseUrl;
  const effectiveClientApiKey = clientApiKey ?? localToken;
  const copy = {
    workspaceTitle: t('ai.integrationsPage.workspaceTitle'),
    workspaceDescription: t('ai.integrationsPage.workspaceDescription'),
    endpointTitle: t('ai.integrationsPage.endpointTitle'),
    endpointHint: t('ai.integrationsPage.endpointHint'),
    gatewayRunning: t('ai.integrationsPage.gatewayRunning'),
    gatewayStopped: t('ai.integrationsPage.gatewayStopped'),
    localTokenLabel: t('ai.integrationsPage.localTokenLabel'),
    installKeyHint: t('ai.integrationsPage.installKeyHint'),
    proxySettings: t('ai.integrationsPage.proxySettings'),
    testInChat: t('ai.integrationsPage.testInChat'),
    transferTitle: t('ai.integrationsPage.transferTitle'),
    transferDescription: t('ai.integrationsPage.transferDescription'),
    importModalDescription: t('ai.integrationsPage.importModalDescription'),
    importAccounts: t('ai.integrationsPage.importAccounts'),
    exportAccounts: t('ai.integrationsPage.exportAccounts'),
    copyFailed: t('ai.integrationsPage.copyFailed'),
    copied: t('ai.integrationsPage.copied'),
    sensitiveConfirm: t('ai.integrationsPage.sensitiveConfirm'),
  };

  const handleCopy = useCallback(
    async (
      label: string,
      value: string,
      requireConfirm = false,
      kind?: 'url' | 'key'
    ) => {
      if (!value) return;
      if (requireConfirm) {
        const ok = await askConfirm({
          title: t('common.copy'),
          message: copy.sensitiveConfirm,
          confirmText: t('common.copy'),
          cancelText: t('common.cancel'),
          variant: 'warning',
        });
        if (!ok) return;
      }

      try {
        await navigator.clipboard.writeText(value);
        if (kind) {
          setCopied(kind);
          window.setTimeout(() => setCopied(current => (current === kind ? null : current)), 2000);
        }
        toast.success(`${copy.copied}: ${label}`);
      } catch (error) {
        console.error('[AiIntegrations] Copy failed:', error);
        toast.error(copy.copyFailed);
      }
    },
    [copy.copied, copy.copyFailed, copy.sensitiveConfirm]
  );

  return (
    <div className="flex h-full flex-col overflow-hidden bg-void-base">
      <Header title={t('sidebar.aiHub')} icon={<Zap size={18} />} />
      <PageHeader
        eyebrow={t('sidebar.aiHub')}
        title={t('aiHub.tabs.connections')}
        description={copy.workspaceDescription}
        className="px-4 py-2.5 md:px-5 md:py-3"
      />

      <div className="flex-1 space-y-3 overflow-y-auto p-3 md:p-4">
        <GlassCard className="w-full max-w-[1600px] overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.06] px-4 py-3">
            <div className="min-w-0">
              <h2 className="text-sm font-semibold text-white">{copy.workspaceTitle}</h2>
              <p className="mt-0.5 text-[11px] text-slate-500">{copy.endpointHint}</p>
            </div>
            <StatusBadge status={gatewayRunning ? 'active' : 'inactive'} size="sm" withDot>
              {gatewayRunning ? copy.gatewayRunning : copy.gatewayStopped}
            </StatusBadge>
          </div>

          <div className="grid xl:grid-cols-[minmax(0,1.35fr)_minmax(260px,0.65fr)]">
            <section className="min-w-0 p-4">
              <div className="mb-3 flex items-center gap-2.5">
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-indigo-500/10 text-indigo-300 ring-1 ring-inset ring-indigo-400/15">
                  <Terminal size={16} />
                </span>
                <h3 className="text-xs font-semibold text-white">{copy.endpointTitle}</h3>
              </div>

              <div className="space-y-3">
                <Input
                  label={t('aiHub.integrations.baseUrl')}
                  value={baseUrl}
                  readOnly
                  className="font-mono text-xs"
                  rightElement={
                    <Button
                      variant="ghost"
                      size="xs"
                      onClick={() =>
                        void handleCopy(t('aiHub.integrations.baseUrl'), baseUrl, false, 'url')
                      }
                      leftIcon={copied === 'url' ? <Check size={14} /> : <Copy size={14} />}
                    >
                      {t('common.copy')}
                    </Button>
                  }
                />
                <Input
                  label={copy.localTokenLabel}
                  value={effectiveClientApiKey}
                  readOnly
                  className="font-mono text-xs"
                  rightElement={
                    <Button
                      variant="ghost"
                      size="xs"
                      onClick={() =>
                        void handleCopy(
                          t('aiHub.integrations.apiKey'),
                          effectiveClientApiKey,
                          true,
                          'key'
                        )
                      }
                      leftIcon={copied === 'key' ? <Check size={14} /> : <Copy size={14} />}
                    >
                      {t('common.copy')}
                    </Button>
                  }
                />
              </div>

              <p className="mt-3 rounded-lg border border-white/[0.06] bg-white/[0.02] px-3 py-2 text-[11px] leading-4 text-slate-400">
                {copy.installKeyHint}
              </p>

              <div className="mt-3 flex flex-wrap gap-2 border-t border-white/[0.06] pt-3">
                <Button
                  variant="primary"
                  size="sm"
                  onClick={() => navigate('/ai/routing')}
                  leftIcon={<Gauge size={14} />}
                >
                  {copy.proxySettings}
                </Button>
                <Button variant="secondary" size="sm" onClick={() => navigate('/ai/chat')}>
                  {copy.testInChat}
                </Button>
              </div>
            </section>

            <section className="border-t border-white/[0.06] bg-white/[0.015] p-4 xl:border-l xl:border-t-0">
              <div className="mb-3 flex items-center gap-2.5">
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-emerald-500/10 text-emerald-300 ring-1 ring-inset ring-emerald-400/15">
                  <FileJson size={16} />
                </span>
                <h3 className="text-xs font-semibold text-white">{copy.transferTitle}</h3>
              </div>
              <p className="text-[11px] leading-4 text-slate-500">{copy.transferDescription}</p>
              <div className="mt-4 grid grid-cols-2 gap-2 xl:grid-cols-1">
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => setTransferMode('import')}
                  leftIcon={<Upload size={14} />}
                >
                  {copy.importAccounts}
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => setTransferMode('export')}
                  leftIcon={<Download size={14} />}
                >
                  {copy.exportAccounts}
                </Button>
              </div>
            </section>
          </div>

        </GlassCard>
        <VellyConnectionCard />
      </div>

      {transferMode ? (
        <AiTransferModal
          isOpen
          onClose={() => setTransferMode(null)}
          transferMode={transferMode}
          showAuthScanActions
          importDescription={copy.importModalDescription}
          authScan={authScan}
          authScanLoading={authScanLoading}
          importPayload={importPayload}
          onImportPayloadChange={setImportPayload}
          importValidation={importValidation}
          importLoading={importLoading}
          onScanAuthFiles={scanAuthFiles}
          onPrepareImportFromScan={handlePrepareImportFromScan}
          onImportPayload={handleImportPayload}
          onImportAllFromScan={handleImportAllFromScan}
          exportFormat={exportFormat}
          onExportFormatChange={setExportFormat}
          exportIncludeSecrets={exportIncludeSecrets}
          onExportIncludeSecretsChange={setExportIncludeSecrets}
          exportPayload={exportPayload}
          exportLoading={exportLoading}
          onGenerateExport={handleGenerateExport}
          onDownloadText={downloadText}
          buildExportFileName={buildExportFileName}
          effectiveExportIncludeSecrets={effectiveExportIncludeSecrets}
          onCopy={(label, value, requireConfirm) => {
            void handleCopy(label, value, requireConfirm);
          }}
        />
      ) : null}
    </div>
  );
}

export default AiIntegrations;

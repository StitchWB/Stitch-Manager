import { useEffect, useState } from 'react';
import { ChevronDown, Copy, Power, RefreshCw, Settings } from 'lucide-react';
import { useNavigate } from 'react-router-dom';

import { t } from '@/lib/i18n';
import { Button, IconButton, Tooltip } from '@/components/ui';
import { cn } from '@/lib/utils';
import type { ProxyStatus, ProxySettings } from '../../../types/generated';
import { useAiGatewayStore } from '../../../stores/aiGateway';
import { useEffectiveAdmin } from '@/hooks/useEffectiveAdmin';

export interface ProxyStatusBarProps {
  proxyStatus: ProxyStatus | null;
  proxySettings: ProxySettings | null;
  clientApiKey: string;
  proxyBusy: boolean;
  proxySaving: boolean;
  onStartStopProxy: () => void;
  onRefreshProxyInfo: () => void;
  onCopy: (label: string, value: string, requireConfirm?: boolean) => void;
  /** When false (default), shows a "Configure" button that links to /ai/routing.
   *  When true, hides it (used inside the Routing tab itself). */
  hideConfigureLink?: boolean;
  /** Single-line layout; base URL, client key, refresh and routing move behind a details toggle. */
  compact?: boolean;
}

function InlineCopyField({
  label,
  value,
  onCopy,
}: {
  label: string;
  value: string;
  onCopy: (label: string, value: string, requireConfirm?: boolean) => void;
}) {
  return (
    <span className="flex min-w-0 items-center gap-1 rounded-md border border-white/[0.06] bg-black/30 px-2 py-1">
      <span className="shrink-0 text-2xs uppercase tracking-wide text-slate-500">{label}</span>
      <span className="max-w-[180px] truncate font-mono text-[11px] text-slate-300" title={value}>
        {value}
      </span>
      <Tooltip content={`${t('aiHub.actions.copy')} · ${label}`}>
        <IconButton
          size="sm"
          variant="ghost"
          onClick={() => onCopy(label, value)}
          aria-label={`${t('aiHub.actions.copy')} ${label}`}
        >
          <Copy size={12} />
        </IconButton>
      </Tooltip>
    </span>
  );
}

export function ProxyStatusBar({
  proxyStatus,
  proxySettings,
  clientApiKey,
  proxyBusy,
  proxySaving,
  onStartStopProxy,
  onRefreshProxyInfo,
  onCopy,
  hideConfigureLink = false,
  compact = false,
}: ProxyStatusBarProps) {
  const navigate = useNavigate();
  const [detailsOpen, setDetailsOpen] = useState(false);
  const gateway = useAiGatewayStore(state => state.routingStatus?.gateway ?? null);
  const fetchRoutingStatus = useAiGatewayStore(state => state.fetchRoutingStatus);
  // get_ai_gateway_routing_status and start/stop_kiro_proxy are admin_only —
  // non-admins skip the fetch and see the gateway chip hidden + the
  // start/stop button disabled.
  const isAdmin = useEffectiveAdmin();

  useEffect(() => {
    if (!isAdmin) return;
    void fetchRoutingStatus();
  }, [fetchRoutingStatus, isAdmin]);
  const running = Boolean(proxyStatus?.running);
  const unreachable = running && Boolean(proxyStatus && !proxyStatus.networkReachable);

  const tint = unreachable
    ? 'border-red-500/20 bg-red-500/[0.04]'
    : running
      ? 'border-emerald-500/20 bg-emerald-500/[0.04]'
      : 'border-white/[0.06] bg-white/[0.02]';
  const dotTone = unreachable ? 'bg-red-400' : running ? 'bg-emerald-400' : 'bg-slate-500';

  const secondaryLine = [
    proxySettings?.appMode
      ? `${t('aiHub.proxy.modeLabel')}: ${proxySettings.appMode}`
      : null,
    proxyStatus?.port ? `${t('aiHub.proxy.portLabel')}: ${proxyStatus.port}` : null,
  ]
    .filter(Boolean)
    .join(' · ');

  const statusDot = (
    <span className="relative flex h-2.5 w-2.5 shrink-0 items-center justify-center">
      {running && !unreachable && (
        <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-40" />
      )}
      <span className={cn('relative h-2 w-2 rounded-full', dotTone)} />
    </span>
  );

  const gatewayLabel = (
    <span className="flex min-w-0 items-center gap-1.5 rounded-md border border-indigo-400/20 bg-indigo-500/[0.08] px-2 py-1">
      <span className={cn('h-2 w-2 rounded-full', gateway === null ? 'bg-slate-500' : gateway.running ? 'bg-emerald-400' : 'bg-amber-400')} />
      <span className="shrink-0 text-[10px] uppercase tracking-wider text-indigo-200">
        {t('aiHub.proxy.gatewayLabel')}
      </span>
      <span className="truncate font-mono text-[11px] text-slate-300">
        {gateway === null ? t('aiHub.proxy.gatewayChecking') : gateway.running ? gateway.baseUrl : t('aiHub.proxy.stopped')}
      </span>
    </span>
  );

  const legacyLabel = (
    <span className="shrink-0 text-[10px] uppercase tracking-wider text-slate-500">
      {t('aiHub.proxy.legacyProxyLabel')}
    </span>
  );

  const statusLabel = (
    <span
      className={cn(
        'shrink-0 text-xs font-semibold',
        unreachable ? 'text-red-300' : running ? 'text-emerald-300' : 'text-slate-400'
      )}
    >
      {unreachable
        ? t('aiHub.proxy.unreachable')
        : running
          ? t('aiHub.proxy.running')
          : t('aiHub.proxy.stopped')}
    </span>
  );

  const startStopButton = (
    <Button
      variant={running ? 'danger' : 'primary'}
      size="xs"
      leftIcon={<Power size={12} />}
      onClick={onStartStopProxy}
      disabled={proxyBusy || proxySaving || !isAdmin}
      title={!isAdmin ? t('permissions.requiresAdmin') : undefined}
    >
      {proxyBusy
        ? t('aiHub.actions.working')
        : running
          ? t('aiHub.actions.stopProxy')
          : t('aiHub.actions.startProxy')}
    </Button>
  );

  const refreshButton = (
    <Tooltip content={t('aiHub.actions.refresh')}>
      <IconButton
        size="sm"
        variant="ghost"
        onClick={onRefreshProxyInfo}
        disabled={proxyBusy || proxySaving}
        aria-label={t('aiHub.actions.refresh')}
      >
        <RefreshCw size={14} className={cn(proxyBusy && 'animate-spin')} />
      </IconButton>
    </Tooltip>
  );

  const routingButton = !hideConfigureLink && (
    <Tooltip content={t('aiHub.tabs.routing')}>
      <IconButton
        size="sm"
        variant="ghost"
        onClick={() => navigate('/ai/routing?tab=rotation')}
        aria-label={t('aiHub.tabs.routing')}
      >
        <Settings size={14} />
      </IconButton>
    </Tooltip>
  );

  if (compact) {
    return (
      <div
        data-testid="proxy-status-bar"
        role="status"
        className={cn('rounded-lg border px-3 py-1.5', tint)}
      >
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          {isAdmin ? gatewayLabel : null}
          <span className="hidden h-4 w-px bg-white/10 sm:block" />
          {legacyLabel}
          {statusDot}
          {statusLabel}
          {proxyStatus?.port ? (
            <span className="shrink-0 text-[10px] uppercase tracking-wider tabular-nums text-slate-500">
              {t('aiHub.proxy.portLabel')}: {proxyStatus.port}
            </span>
          ) : null}
          <span className="ml-auto flex shrink-0 items-center gap-1.5">
            <Button
              variant="ghost"
              size="xs"
              rightIcon={<ChevronDown size={12} className={cn(detailsOpen && 'rotate-180')} />}
              onClick={() => setDetailsOpen(open => !open)}
              aria-expanded={detailsOpen}
            >
              {t('aiHub.proxy.details')}
            </Button>
            {startStopButton}
          </span>
        </div>
        {detailsOpen && (
          <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-white/[0.06] pt-1.5">
            <InlineCopyField
              label={t('aiHub.proxy.clientApiKey')}
              value={clientApiKey}
              onCopy={onCopy}
            />
            <span className="ml-auto flex shrink-0 items-center gap-1.5">
              {refreshButton}
              {routingButton}
            </span>
          </div>
        )}
      </div>
    );
  }

  return (
    <div
      data-testid="proxy-status-bar"
      role="status"
      className={cn('flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border px-3 py-1.5', tint)}
    >
      {isAdmin ? gatewayLabel : null}
      <span className="hidden h-4 w-px bg-white/10 sm:block" />
      {legacyLabel}
      {statusDot}
      {statusLabel}
      {secondaryLine && (
        <span className="hidden shrink-0 text-[10px] uppercase tracking-wider tabular-nums text-slate-500 md:inline">
          {secondaryLine}
        </span>
      )}

      <InlineCopyField
        label={t('aiHub.proxy.clientApiKey')}
        value={clientApiKey}
        onCopy={onCopy}
      />

      <span className="ml-auto flex shrink-0 items-center gap-1.5">
        {startStopButton}
        {refreshButton}
        {routingButton}
      </span>
    </div>
  );
}

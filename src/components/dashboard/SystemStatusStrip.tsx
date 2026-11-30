import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity,
  Calendar,
  Loader2,
  Pause,
  Play,
  Repeat,
  Server,
  Shield,
  Zap,
} from 'lucide-react';
import { toast } from 'sonner';

import { t } from '@/lib/i18n';
import { IconButton, Toggle, Tooltip } from '@/components/ui';
import { cn, formatDateTime, formatTime } from '@/lib/utils';

import { useAiProxyStore, startProxyStatusPolling, stopProxyStatusPolling } from '../../stores/aiProxy';
import type { SettingsData } from '@/types/generated';
import {
  startAiProxy,
  stopAiProxy,
} from '../../lib/backend/modules/aiProxy';
import { updateSettings } from '../../lib/backend/modules/settings';
import {
  updateBackgroundManagerConfig,
  type BackgroundManagerConfig,
} from '../../lib/backend/modules/backgroundManager';
import {
  useSchedulerStore,
  startTaskPolling,
  stopTaskPolling,
  startSchedulerStatusPolling,
  stopSchedulerStatusPolling,
} from '../../stores/scheduler';
import { useSettingsStore } from '../../stores/settings';
import { useAiGatewayStore } from '../../stores/aiGateway';
import { useAuthStore } from '../../stores/auth';
import { useEffectiveAdmin } from '@/hooks/useEffectiveAdmin';

function formatNextRun(unixSeconds: number | null): string {
  if (!unixSeconds) return t('dashboard.systemStrip.scheduler.noNextRun');
  const date = new Date(unixSeconds * 1000);
  const now = new Date();
  const diffMs = date.getTime() - now.getTime();
  const sameDay = date.toDateString() === now.toDateString();
  if (diffMs <= 0) return t('dashboard.systemStrip.scheduler.due');
  if (sameDay) {
    return formatTime(date, { hour: '2-digit', minute: '2-digit' });
  }
  return formatDateTime(date, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

interface CellProps {
  icon: React.ReactNode;
  label: string;
  value: React.ReactNode;
  active: boolean;
  warning?: boolean;
  loading?: boolean;
  control?: React.ReactNode;
  tooltip?: string;
}

function StatusCell({
  icon,
  label,
  value,
  active,
  warning,
  loading,
  control,
  tooltip,
}: CellProps) {
  const dotClass = warning
    ? 'bg-amber-400 shadow-[0_0_6px_rgba(251,191,36,0.6)]'
    : active
      ? 'bg-emerald-400 shadow-[0_0_6px_rgba(52,211,153,0.6)]'
      : 'bg-slate-600';

  const content = (
    <div className="flex items-center gap-1.5 px-2 h-8 rounded-md bg-white/[0.03] border border-white/[0.06] min-w-0">
      <span className="relative flex items-center justify-center text-slate-400 shrink-0">
        {loading ? <Loader2 className="w-3 h-3 animate-spin" /> : icon}
      </span>
      <span className={cn('w-1.5 h-1.5 rounded-full shrink-0', dotClass)} />
      <span className="text-[10px] uppercase tracking-wider text-slate-400 truncate shrink-0">
        {label}
      </span>
      <span className="text-[11px] text-slate-200 tabular-nums truncate min-w-0">{value}</span>
      {control && <div className="ml-auto shrink-0">{control}</div>}
    </div>
  );

  return tooltip ? <Tooltip content={tooltip}>{content}</Tooltip> : content;
}

export function SystemStatusStrip() {
  const proxyStatus = useAiProxyStore(state => state.status);
  const setProxyStatus = useAiProxyStore(state => state.setStatus);
  const gatewayStatus = useAiGatewayStore(state => state.routingStatus?.gateway ?? null);
  const fetchRoutingStatus = useAiGatewayStore(state => state.fetchRoutingStatus);

  // Read from settings store instead of fetching
  const settings = useSettingsStore(state => state.settings);
  const bgConfig = useSettingsStore(state => state.backgroundManagerConfig);
  
  const autoReplenishEnabled = Boolean(settings?.autoReplenishEnabled);
  const [nextRunUnix, setNextRunUnix] = useState<number | null>(null);

  const tasks = useSchedulerStore(state => state.tasks);
  const isRunning = useSchedulerStore(state => state.isRunning);
  const statusError = useSchedulerStore(state => state.statusError);
  const startScheduler = useSchedulerStore(state => state.startScheduler);
  const stopScheduler = useSchedulerStore(state => state.stopScheduler);

  const [proxyBusy, setProxyBusy] = useState(false);
  const [schedulerBusy, setSchedulerBusy] = useState(false);

  // Gate-aware controls:
  //  - gateway status poll / proxy & scheduler start-stop / auto-switch are
  //    admin_only commands → admin role required.
  //  - the replenish toggle writes update_settings → section.settings key.
  const isAdmin = useEffectiveAdmin();
  const canEditSettings = useAuthStore(state => state.hasPermission('section.settings'));

  const proxyRunning = proxyStatus?.running ?? false;
  const proxyPort = proxyStatus?.port ?? null;
  const gatewayRunning = gatewayStatus?.running ?? false;
  const gatewayPort = gatewayStatus?.port ?? null;
  const bridgeOnline = true; // Python backend always available

  // Derive nextRun from store tasks (polled centrally) instead of fetching.
  useEffect(() => {
    queueMicrotask(() => {
    const enabled = tasks.filter(task => task.enabled && task.nextRun > 0);
    setNextRunUnix(
      enabled.length > 0 ? Math.min(...enabled.map(task => task.nextRun)) : null
    );
    });
  }, [tasks]);

  useEffect(() => {
    startProxyStatusPolling();
    startSchedulerStatusPolling();
    startTaskPolling();
    // get_ai_gateway_routing_status is admin_only — skip the poll entirely
    // for non-admins so the cell shows a neutral state, not 403 spam.
    if (!isAdmin) {
      return () => {
        stopProxyStatusPolling();
        stopSchedulerStatusPolling();
        stopTaskPolling();
      };
    }
    void fetchRoutingStatus();
    const gatewayTimer = window.setInterval(() => void fetchRoutingStatus(), 30_000);
    return () => {
      stopProxyStatusPolling();
      stopSchedulerStatusPolling();
      stopTaskPolling();
      window.clearInterval(gatewayTimer);
    };
  }, [fetchRoutingStatus, isAdmin]);

  const handleToggleProxy = useCallback(async () => {
    setProxyBusy(true);
    try {
      const next = proxyRunning ? await stopAiProxy() : await startAiProxy();
      setProxyStatus(next);
    } catch (err) {
      console.error('[SystemStatusStrip] proxy toggle:', err);
      toast.error(t('dashboard.systemStrip.proxy.toggleFailed'));
    } finally {
      setProxyBusy(false);
    }
  }, [proxyRunning, setProxyStatus]);

  const handleToggleReplenish = useCallback(
    async (next: boolean) => {
      // Optimistic update
      const prev = useSettingsStore.getState().settings;
        useSettingsStore.setState({ settings: { ...(prev ?? {}), autoReplenishEnabled: next } as SettingsData });
      try {
        await updateSettings({ autoReplenishEnabled: next });
      } catch (err) {
        console.error('[SystemStatusStrip] replenish toggle:', err);
        useSettingsStore.setState({ settings: prev });
        toast.error(t('dashboard.systemStrip.replenish.toggleFailed'));
      }
    },
    []
  );

  const handleToggleAutoSwitch = useCallback(
    async (next: boolean) => {
      if (!bgConfig) return;
      const previous = bgConfig;
      const updated: BackgroundManagerConfig = { ...bgConfig, autoSwitchEnabled: next };
      // Optimistic update
      useSettingsStore.getState().setBackgroundManagerConfig(updated);
      try {
        await updateBackgroundManagerConfig(updated);
      } catch (err) {
        console.error('[SystemStatusStrip] auto-switch toggle:', err);
        useSettingsStore.getState().setBackgroundManagerConfig(previous);
        toast.error(t('dashboard.systemStrip.autoSwitch.toggleFailed'));
      }
    },
    [bgConfig]
  );

  const handleToggleScheduler = useCallback(async () => {
    setSchedulerBusy(true);
    try {
      if (isRunning) {
        await stopScheduler();
      } else {
        await startScheduler();
      }
    } catch (err) {
      console.error('[SystemStatusStrip] scheduler toggle:', err);
      toast.error(t('dashboard.systemStrip.scheduler.toggleFailed'));
    } finally {
      setSchedulerBusy(false);
    }
  }, [isRunning, startScheduler, stopScheduler]);

  const gatewayValue = useMemo(() => {
    if (!isAdmin) return t('permissions.requiresAdmin');
    if (!gatewayStatus) return t('dashboard.systemStrip.gateway.checking');
    if (gatewayRunning) {
      return gatewayPort
        ? t('dashboard.systemStrip.gateway.runningAt', { port: gatewayPort })
        : t('dashboard.systemStrip.stateOn');
    }
    return t('dashboard.systemStrip.gateway.stopped');
  }, [isAdmin, gatewayStatus, gatewayRunning, gatewayPort]);

  const proxyValue = useMemo(() => {
    if (proxyBusy) return t('common.loading');
    if (proxyRunning) {
      return proxyPort
        ? t('dashboard.systemStrip.proxy.runningAt', { port: proxyPort })
        : t('dashboard.systemStrip.proxy.running');
    }
    return t('dashboard.systemStrip.proxy.stopped');
  }, [proxyBusy, proxyRunning, proxyPort]);

  const schedulerValue = useMemo(() => {
    if (schedulerBusy) return t('common.loading');
    if (statusError !== null) return t('dashboard.systemStrip.scheduler.unknown');
    if (!isRunning) return t('dashboard.systemStrip.scheduler.stopped');
    if (nextRunUnix === null) {
      return t('dashboard.systemStrip.scheduler.runningNoNext');
    }
    return t('dashboard.systemStrip.scheduler.runningWithNext', {
      next: formatNextRun(nextRunUnix),
    });
  }, [schedulerBusy, statusError, isRunning, nextRunUnix]);

  return (
    <section
      aria-label={t('dashboard.systemStrip.ariaLabel')}
      className="shrink-0 flex items-center gap-1.5 h-10 px-1 rounded-lg bg-white/[0.02] border border-white/[0.06] overflow-x-auto"
    >
      <div className="flex-1 min-w-[170px] h-8">
        <StatusCell
          icon={<Zap size={12} />}
          label={t('dashboard.systemStrip.gateway.label')}
          value={gatewayValue}
          active={gatewayRunning}
          warning={gatewayStatus !== null && !gatewayRunning}
          tooltip={t('dashboard.systemStrip.gateway.tooltip')}
        />
      </div>

      <div className="flex-1 min-w-[170px] h-8">
        <StatusCell
          icon={<Server size={12} />}
          label={t('dashboard.systemStrip.proxy.label')}
          value={proxyValue}
          active={proxyRunning}
          loading={proxyBusy}
          tooltip={
            !isAdmin
              ? t('permissions.requiresAdmin')
              : proxyRunning
                ? t('dashboard.systemStrip.proxy.tooltipStop')
                : t('dashboard.systemStrip.proxy.tooltipStart')
          }
          control={
            <IconButton
              size="sm"
              variant={proxyRunning ? 'danger' : 'success'}
              onClick={handleToggleProxy}
              disabled={proxyBusy || !isAdmin}
              aria-label={
                proxyRunning
                  ? t('dashboard.systemStrip.proxy.tooltipStop')
                  : t('dashboard.systemStrip.proxy.tooltipStart')
              }
            >
              {proxyRunning ? <Pause size={12} /> : <Play size={12} />}
            </IconButton>
          }
        />
      </div>

      <div className="flex-1 min-w-[170px] h-8">
        <StatusCell
          icon={<Activity size={12} />}
          label={t('dashboard.systemStrip.replenish.label')}
          value={
            autoReplenishEnabled
              ? t('dashboard.systemStrip.stateOn')
              : t('dashboard.systemStrip.stateOff')
          }
          active={autoReplenishEnabled}
          tooltip={
            !canEditSettings
              ? t('permissions.requiresPermission')
              : t('dashboard.systemStrip.replenish.tooltip')
          }
          control={
            <Toggle
              label=""
              checked={autoReplenishEnabled}
              onChange={handleToggleReplenish}
              disabled={!canEditSettings}
            />
          }
        />
      </div>

      <div className="flex-1 min-w-[170px] h-8">
        <StatusCell
          icon={<Repeat size={12} />}
          label={t('dashboard.systemStrip.autoSwitch.label')}
          value={
            bgConfig?.autoSwitchEnabled
              ? t('dashboard.systemStrip.stateOn')
              : t('dashboard.systemStrip.stateOff')
          }
          active={Boolean(bgConfig?.autoSwitchEnabled)}
          warning={Boolean(bgConfig?.autoSwitchEnabled) && !proxyRunning}
          tooltip={
            !isAdmin
              ? t('permissions.requiresAdmin')
              : proxyRunning
                ? t('dashboard.systemStrip.autoSwitch.tooltip')
                : t('dashboard.systemStrip.autoSwitch.tooltipDisabled')
          }
          control={
            <Toggle
              label=""
              checked={Boolean(bgConfig?.autoSwitchEnabled)}
              onChange={handleToggleAutoSwitch}
              disabled={!bgConfig || !proxyRunning || !isAdmin}
            />
          }
        />
      </div>

      <div className="flex-1 min-w-[170px] h-8">
        <StatusCell
          icon={<Calendar size={12} />}
          label={t('dashboard.systemStrip.scheduler.label')}
          value={schedulerValue}
          active={isRunning && statusError === null}
          warning={statusError !== null}
          loading={schedulerBusy}
          tooltip={
            !isAdmin
              ? t('permissions.requiresAdmin')
              : isRunning
                ? t('dashboard.systemStrip.scheduler.tooltipStop')
                : t('dashboard.systemStrip.scheduler.tooltipStart')
          }
          control={
            <IconButton
              size="sm"
              variant={isRunning ? 'danger' : 'success'}
              onClick={handleToggleScheduler}
              disabled={schedulerBusy || !isAdmin}
              aria-label={
                isRunning
                  ? t('dashboard.systemStrip.scheduler.tooltipStop')
                  : t('dashboard.systemStrip.scheduler.tooltipStart')
              }
            >
              {isRunning ? <Pause size={12} /> : <Play size={12} />}
            </IconButton>
          }
        />
      </div>

      <div className="flex-1 min-w-[140px] h-8">
        <StatusCell
          icon={<Shield size={12} />}
          label={t('dashboard.systemStrip.bridge.label')}
          value={
            bridgeOnline
              ? t('dashboard.systemStrip.bridge.online')
              : t('dashboard.systemStrip.bridge.offline')
          }
          active={bridgeOnline}
          warning={!bridgeOnline}
          tooltip={t('dashboard.systemStrip.bridge.tooltip')}
        />
      </div>
    </section>
  );
}

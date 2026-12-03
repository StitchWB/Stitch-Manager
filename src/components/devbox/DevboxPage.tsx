import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Loader2,
  Play,
  Plus,
  RefreshCw,
  ShieldAlert,
  Stethoscope,
  Terminal,
} from 'lucide-react';
import Header from '@/components/layout/Header';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { askConfirm } from '@/components/ui/ConfirmDialogHost';
import { IconButton } from '@/components/ui/IconButton';
import { OverflowMenu } from '@/components/ui/OverflowMenu';
import { Select } from '@/components/ui/Select';
import { TabButton } from '@/components/ui/TabButton';
import { Tooltip } from '@/components/ui/Tooltip';
import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import { toast } from 'sonner';
import { useAppStore } from '@/stores/app';
import {devboxActionFinished,
  devboxIngressControl,
  devboxNormalizeCards,
  devboxNormalizeEventRows,
  devboxNormalizeGateway,
  devboxObservedRows,
  devboxPermissionReply,
  devboxPoll,
  devboxProfilesList,
  devboxProfileUse,
  devboxRunDoctor,
  devboxStackDown,
  devboxStackFullDown,
  devboxStackStart,
  devboxTime,
  devboxVitalValue,
  type DevboxAccepted,
  type DevboxJobRow,
  type DevboxPermissionRow,
  type DevboxProfileRow,
} from '@/lib/backend/modules/devbox';
import { STATE_DOT, stackVitalState, type VitalState } from './state';
import { useDevboxPoll } from './useDevboxPoll';
import { runDevboxAction } from './runAction';
import { actionFeedbackCopy, extractActionFailureLine } from './actionFeedback';
import { humanizeDevboxError } from './humanError';
import { DEVBOX_REFRESH_MS } from './constants';
import { DevboxAgent } from './DevboxAgent';
import { DevboxConnect } from './DevboxConnect';
import { DevboxLogs } from './DevboxLogs';
import { DevboxOverview } from './DevboxOverview';
import { DevboxProjects } from './DevboxProjects';
import { DevboxServices } from './DevboxServices';
import { useDevboxConnect, type DevboxTab } from './useDevboxConnect';

const BUSY_CHIP: Record<string, string> = {
  stack_start: 'devboxPage.stackBusyStart',
  run_doctor: 'devboxPage.stackBusyDoctor',
  stack_down: 'devboxPage.stackBusyStop',
  stack_full_down: 'devboxPage.stackBusyStop',
};

const COMPOSITE_CHIP: Record<VitalState, string> = {
  healthy: 'devboxPage.stackOk',
  degraded: 'devboxPage.stackDegraded',
  down: 'devboxPage.stackStopped',
  unknown: 'devboxPage.stackUnknown',
  pending: 'devboxPage.stackUnknown',
  disabled: 'devboxPage.stackUnknown',
};

const TABS: DevboxTab[] = ['overview', 'connect', 'agent', 'services', 'projects', 'logs'];

const TAB_LABEL_KEYS: Record<DevboxTab, string> = {
  overview: 'devboxPage.tabOverview',
  connect: 'devboxPage.tabConnect',
  agent: 'devboxPage.tabAgent',
  services: 'devboxPage.tabServices',
  projects: 'devboxPage.tabProjects',
  logs: 'devboxPage.tabLogs',
};

const INITIAL_MOUNTED: Record<DevboxTab, boolean> = {
  overview: true,
  connect: false,
  agent: false,
  services: false,
  projects: false,
  logs: false,
};

export function DevboxPage() {
  const language = useAppStore(s => s.language);
  void language;

  const poll = useDevboxPoll(devboxPoll, DEVBOX_REFRESH_MS);
  const { reload: reloadPoll } = poll;

  const [profiles, setProfiles] = useState<DevboxProfileRow[] | null>(null);
  const [profilesError, setProfilesError] = useState<string | null>(null);
  const [profilesTick, setProfilesTick] = useState(0);
  const reloadProfiles = useCallback(() => setProfilesTick(x => x + 1), []);

  useEffect(() => {
    let cancelled = false;
    devboxProfilesList()
      .then(rows => {
        if (cancelled) return;
        setProfiles(Array.isArray(rows) ? rows : []);
        setProfilesError(null);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setProfilesError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [profilesTick]);

  useEffect(() => {
    if (!profilesError) return;
    const timer = window.setTimeout(() => setProfilesTick(x => x + 1), 5000);
    return () => window.clearTimeout(timer);
  }, [profilesError, profilesTick]);

  const [pending, setPending] = useState(false);
  const [promptTick, setPromptTick] = useState(0);
  const [dismissedPermissions, setDismissedPermissions] = useState<string[]>([]);

  const onAction = useCallback(
    (action: Promise<DevboxAccepted>) => {
      setPending(true);
      return runDevboxAction(action, () => {
        reloadProfiles();
        reloadPoll();
        setPromptTick(x => x + 1);
      }).finally(() => setPending(false));
    },
    [reloadProfiles, reloadPoll],
  );

  const onPermissionReply = useCallback(
    (id: string, decision: 'once' | 'reject') => {
      setPending(true);
      void runDevboxAction(
        devboxPermissionReply(id, decision),
        () => {
          reloadProfiles();
          reloadPoll();
          setPromptTick(x => x + 1);
        },
        () => setDismissedPermissions(prev => (prev.includes(id) ? prev : [...prev, id])),
      ).finally(() => setPending(false));
    },
    [reloadProfiles, reloadPoll],
  );

  const cards = useMemo(() => devboxNormalizeCards(poll.data?.overview), [poll.data]);
  const gateway = useMemo(() => devboxNormalizeGateway(poll.data?.overview), [poll.data]);
  const status = poll.data?.action_status ?? null;

  // «Ничто не умирает молча»: единый watcher над action_status.recent[] —
  // терминальный результат КАЖДОЙ мутации становится тостом с человеческой
  // формулировкой и, при наличии, последней осмысленной строкой вывода.
  const seenActionIds = useRef<Set<string> | null>(null);
  useEffect(() => {
    if (status === null || status === undefined) return;
    const rows = status.recent ?? [];
    const terminal = rows.filter(r => devboxActionFinished(r));
    if (seenActionIds.current === null) {
      // первый реальный снапшот — история до открытия страницы, не новости;
      // всё, что появится ПОСЛЕ, — терминальные результаты при нас
      seenActionIds.current = new Set(terminal.map(r => r.id));
      return;
    }
    const seen = seenActionIds.current;
    for (const row of [...terminal].reverse()) {
      if (seen.has(row.id)) continue;
      seen.add(row.id);
      const payload = (row.payload ?? null) as Record<string, unknown> | null;
      const reasonLine = extractActionFailureLine(payload);
      const failed = row.exit !== 0 && row.exit !== null && row.exit !== undefined;
      if (row.cmd === 'run_doctor') {
        if (!failed) toast.success(t('devboxPage.toastDoctorDone'));
        else toast.warning(t('devboxPage.toastDoctorFailed'));
        continue;
      }
      if (row.cmd === 'cockpit_open' && !failed) {
        const url = typeof payload?.url === 'string' ? payload.url : null;
        toast.success(
          t('devboxPage.toastCockpitDone'),
          url
            ? {
                action: {
                  label: t('devboxPage.toastCockpitOpen'),
                  onClick: () => window.open(url, '_blank', 'noopener,noreferrer'),
                },
              }
            : undefined,
        );
        continue;
      }
      const copy = actionFeedbackCopy(row.cmd);
      if (copy === null) continue;
      if (!failed) {
        toast.success(t(copy.okKey));
      } else {
        toast.error(reasonLine !== null ? `${t(copy.failKey)}: ${reasonLine}` : t(copy.failKey));
      }
    }
  }, [status]);

  // watchdog зависших команд: busy дольше ~3 минут без терминальной строки —
  // предупреждаем и указываем, куда смотреть
  const stuckWatch = useRef<{ id: string; since: number; warned: boolean } | null>(null);
  useEffect(() => {
    const current = status?.current ?? null;
    if (status?.busy !== true || current === null) {
      stuckWatch.current = null;
      return;
    }
    if (stuckWatch.current === null || stuckWatch.current.id !== current.id) {
      stuckWatch.current = { id: current.id, since: Date.now(), warned: false };
      return;
    }
    if (stuckWatch.current.warned) return;
    if (Date.now() - stuckWatch.current.since > 180_000) {
      stuckWatch.current.warned = true;
      toast.warning(t('devboxPage.actionStuckSlow'), {
        description: t('devboxPage.actionStuckHint'),
      });
    }
  }, [status]);

  const jobs = useMemo(() => devboxObservedRows<DevboxJobRow>(poll.data?.jobs), [poll.data]);
  const permissions = useMemo(() => {
    const observed = devboxObservedRows<DevboxPermissionRow>(poll.data?.permissions);
    const rows = dismissedPermissions.length
      ? observed.rows.filter(row => !dismissedPermissions.includes(row.id))
      : observed.rows;
    return { rows, bridge: observed.bridge };
  }, [poll.data, dismissedPermissions]);

  

  const events = useMemo(() => devboxNormalizeEventRows(poll.data?.events), [poll.data]);
  const busy = status?.busy === true || pending;

  const refreshAll = useCallback(() => {
    reloadPoll();
    reloadProfiles();
  }, [reloadPoll, reloadProfiles]);

  const [tab, setTab] = useState<DevboxTab>('overview');
  const [mounted, setMounted] = useState<Record<DevboxTab, boolean>>(INITIAL_MOUNTED);
  const [addSignal, setAddSignal] = useState(0);
  const [seedSignal, setSeedSignal] = useState(0);
  const [pendingProfile, setPendingProfile] = useState<string | null>(null);

  const openTab = useCallback((next: DevboxTab) => {
    setTab(next);
    setMounted(prev => (prev[next] ? prev : { ...prev, [next]: true }));
  }, []);

  const activeProfileRow = useMemo(
    () => (Array.isArray(profiles) ? profiles.find(row => row.active) ?? null : null),
    [profiles],
  );
  const activeProfile = activeProfileRow?.name ?? '';

  const connect = useDevboxConnect({
    activeProfile,
    cards,
    actionStatus: status,
    gateway,
    envVersion: poll.data?.env_version,
    busy,
    onAction,
    onChanged: refreshAll,
  });

  const composite = stackVitalState(cards);
  const ingressUp = devboxVitalValue(cards, 'ingress') === 'up';
  const current = status?.current;
  const busyAction = busy && current ? current : null;
  const chip = busyAction
    ? { dot: 'bg-slate-500', key: BUSY_CHIP[busyAction.cmd] ?? 'devboxPage.stackBusy' }
    : { dot: STATE_DOT[composite], key: COMPOSITE_CHIP[composite] };
  const busyLabel = busyAction
    ? busyAction.cmd === 'stack_start'
      ? t('devboxPage.busyStarting')
      : busyAction.cmd === 'stack_down' || busyAction.cmd === 'stack_full_down'
        ? t('devboxPage.busyStopping')
        : t('devboxPage.busyRunning')
    : null;
  const busyProgress = busyAction
    ? t('devboxPage.progress', { cmd: busyAction.cmd, time: devboxTime(busyAction.startedAt) })
    : null;

  const profileOptions = (Array.isArray(profiles) ? profiles : []).map(row => ({
    value: row.name,
    label: `${row.name} · ${row.mode}`,
  }));

  const onProfileSelect = useCallback(
    (value: string) => {
      if (value === activeProfile) return;
      // селект показывает цель сразу — иначе «откат» читается как «не сменилось»
      setPendingProfile(value);
      void onAction(devboxProfileUse(value)).then(accepted => {
        if (!accepted) setPendingProfile(null);
      });
    },
    [activeProfile, onAction],
  );

  useEffect(() => {
    if (pendingProfile !== null && activeProfile === pendingProfile) {
      setPendingProfile(null);
    }
  }, [activeProfile, pendingProfile]);

  const lastProfileUseId = useRef<string | null | undefined>(undefined);
  useEffect(() => {
    const rows = status?.recent ?? [];
    const done = [...rows]
      .reverse()
      .find(row => row.cmd === 'profile_use' && devboxActionFinished(row));
    if (!done) return;
    if (lastProfileUseId.current === undefined) {
      lastProfileUseId.current = done.id;
      return;
    }
    if (lastProfileUseId.current === done.id) return;
    lastProfileUseId.current = done.id;
    if (done.exit !== 0) setPendingProfile(null);
  }, [status]);

  const openProjects = useCallback(() => {
    setAddSignal(0);
    setSeedSignal(0);
    openTab('projects');
  }, [openTab]);

  const openNewProject = useCallback(() => {
    openTab('projects');
    setAddSignal(x => x + 1);
  }, [openTab]);

  const onMcpConfigure = useCallback(() => {
    openTab('projects');
    setSeedSignal(x => x + 1);
  }, [openTab]);

  const projectOptions = [
    ...profileOptions,
    { value: '__add', label: t('devboxPage.projectAddOption') },
    { value: '__manage', label: t('devboxPage.projectManageOption') },
  ];

  const onProjectSelect = useCallback(
    (value: string) => {
      if (value === '__add') {
        openNewProject();
        return;
      }
      if (value === '__manage') {
        openProjects();
        return;
      }
      onProfileSelect(value);
    },
    [onProfileSelect, openProjects, openNewProject],
  );

  const controlBar = (
    <div className="flex flex-wrap items-center justify-end gap-2">
      <Select
        aria-label={t('devboxPage.headerProjectLabel')}
        containerClassName="w-24 sm:w-56"
        options={projectOptions}
        placeholder={activeProfile ? undefined : t('devboxPage.profileSelectEmpty')}
        value={pendingProfile ?? activeProfile}
        data-testid="devbox-profile-select"
        onValueChange={onProjectSelect}
      />
      <IconButton
        size="md"
        variant="ghost"
        className="hidden sm:inline-flex"
        aria-label={t('devboxPage.editorCreateTitle')}
        tooltip={t('devboxPage.editorCreateTitle')}
        data-testid="devbox-new-project"
        onClick={openNewProject}
      >
        <Plus size={16} />
      </IconButton>
      <span
        className="flex items-center gap-1.5 whitespace-nowrap text-2xs text-slate-400"
        data-testid="devbox-stack-badge"
      >
        <span className={cn('h-1.5 w-1.5 shrink-0 rounded-full', chip.dot)} aria-hidden />
        {t(chip.key)}
      </span>
      <Tooltip
        content={
          busyProgress ??
          (composite === 'healthy' ? t('devboxPage.tipRestart') : t('devboxPage.tipStart'))
        }
      >
        <Button
          size="sm"
          variant={composite === 'healthy' ? 'ghost' : 'primary'}
          disabled={busy || activeProfile === ''}
          title={busyProgress ?? undefined}
          leftIcon={busyAction ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />}
          data-testid="devbox-stack-start"
          onClick={() => onAction(devboxStackStart(activeProfile, false))}
        >
          {busyLabel ??
            (composite === 'healthy' ? t('devboxPage.restart') : t('devboxPage.promptChipStackStart'))}
        </Button>
      </Tooltip>
      <OverflowMenu
        triggerLabel={t('devboxPage.headerMore')}
        triggerTestId="devbox-more-toggle"
        items={[
          {
            id: 'doctor',
            label: t('devboxPage.controlDoctor'),
            icon: <Stethoscope size={14} />,
            testId: 'devbox-control-doctor',
            disabled: busy,
            onSelect: () => onAction(devboxRunDoctor()),
          },
          {
            id: 'ingress',
            label: ingressUp ? t('devboxPage.controlIngressOn') : t('devboxPage.controlIngressOff'),
            testId: 'devbox-control-ingress',
            disabled: busy || cards === null,
            onSelect: () =>
              void askConfirm({
                title: ingressUp
                  ? t('devboxPage.controlIngressOn')
                  : t('devboxPage.controlIngressOff'),
                message: t('devboxPage.tipIngress'),
                confirmText: t('common.confirm'),
                cancelText: t('common.cancel'),
                variant: 'warning',
              }).then(confirmed => {
                if (confirmed) onAction(devboxIngressControl(ingressUp ? 'down' : 'up'));
              }),
          },
          {
            id: 'stop-services',
            label: t('devboxPage.controlStopServices'),
            icon: <ShieldAlert size={14} />,
            testId: 'devbox-control-stop-services',
            disabled: busy,
            onSelect: () =>
              void askConfirm({
                title: t('devboxPage.controlStopServices'),
                message: t('devboxPage.tipStopServices'),
                confirmText: t('common.confirm'),
                cancelText: t('common.cancel'),
                variant: 'warning',
              }).then(confirmed => {
                if (confirmed) onAction(devboxStackDown());
              }),
          },
          {
            id: 'stop-all',
            label: t('devboxPage.controlStopAll'),
            icon: <ShieldAlert size={14} />,
            tone: 'danger',
            testId: 'devbox-control-stop-all',
            disabled: busy,
            onSelect: () =>
              void askConfirm({
                title: t('devboxPage.controlStopAll'),
                message: t('devboxPage.tipStopAll'),
                confirmText: t('common.confirm'),
                cancelText: t('common.cancel'),
                variant: 'danger',
              }).then(confirmed => {
                if (confirmed) onAction(devboxStackFullDown());
              }),
          },
        ]}
      />
      <IconButton
        onClick={refreshAll}
        size="md"
        variant="ghost"
        className="hidden sm:inline-flex"
        aria-label={t('devboxPage.refresh')}
        tooltip={t('devboxPage.refresh')}
        data-testid="devbox-refresh"
      >
        <RefreshCw size={16} />
      </IconButton>
    </div>
  );

  return (
    <div className="flex flex-col h-full overflow-hidden bg-void-base">
      <Header title={t('devboxPage.title')} icon={<Terminal size={18} />} actions={controlBar} />
      <div
        className="flex items-center gap-1 overflow-x-auto border-b border-white/[0.06] px-4 pt-1.5"
        data-testid="devbox-tabs"
      >
        {TABS.map(id => (
          <TabButton
            key={id}
            size="sm"
            appearance="workspace"
            active={tab === id}
            label={
              id === 'agent' && permissions.rows.length > 0 ? (
                <span className="inline-flex items-center gap-1.5">
                  {t(TAB_LABEL_KEYS[id])}
                  <Badge size="sm" variant="warning" data-testid="devbox-tab-agent-count">
                    {permissions.rows.length}
                  </Badge>
                </span>
              ) : (
                t(TAB_LABEL_KEYS[id])
              )
            }
            data-testid={`devbox-tab-${id}`}
            onClick={() => openTab(id)}
          />
        ))}
      </div>
      <div className="flex flex-1 min-h-0 flex-col gap-4 overflow-y-auto p-4">
        {poll.error !== null && (
          <div
            className="flex shrink-0 items-center gap-3 rounded-lg border border-amber-500/25 bg-amber-500/[0.06] px-3 py-2"
            data-testid="devbox-poll-error-banner"
          >
            <ShieldAlert size={14} className="shrink-0 text-amber-300" aria-hidden />
            <div className="flex min-w-0 flex-col">
              <span className="text-xs font-medium text-amber-100">
                {t('devboxPage.pollErrorBanner')}
              </span>
              <span className="text-2xs text-slate-400">{humanizeDevboxError(poll.error, { plugin: true })}</span>
            </div>
            <Button
              size="xs"
              variant="secondary"
              className="ml-auto shrink-0"
              data-testid="devbox-poll-error-retry"
              onClick={reloadPoll}
            >
              {t('devboxPage.refresh')}
            </Button>
          </div>
        )}
        {activeProfile === '' && (
          <div
            className="flex shrink-0 items-center gap-3 rounded-lg border border-indigo-500/25 bg-indigo-500/[0.06] px-3 py-2"
            data-testid="devbox-onboard-project"
          >
            <div className="flex min-w-0 flex-col">
              <span className="text-xs font-medium text-indigo-100">
                {t('devboxPage.onboardNeedProject')}
              </span>
              <span className="text-2xs text-slate-400">
                {t('devboxPage.onboardNeedProjectDesc')}
              </span>
            </div>
            <Button
              size="xs"
              variant="secondary"
              className="ml-auto shrink-0"
              data-testid="devbox-onboard-new-project"
              onClick={openNewProject}
            >
              {t('devboxPage.projectAddOption')}
            </Button>
          </div>
        )}

        {mounted.overview && (
          <div className={cn(tab !== 'overview' && 'hidden')} data-testid="devbox-panel-overview">
            <DevboxOverview
              connect={connect}
              gateway={gateway}
              permissions={permissions}
              events={events}
              busy={busy}
              pollError={poll.error}
              onOpenTab={openTab}
              onConfigureMcp={onMcpConfigure}
              onRefresh={refreshAll}
            />
          </div>
        )}

        {mounted.connect && (
          <div className={cn(tab !== 'connect' && 'hidden')} data-testid="devbox-panel-connect">
            <DevboxConnect connect={connect} busy={busy} />
          </div>
        )}

        {mounted.agent && (
          <div
            className={cn('flex w-full flex-col gap-4', tab !== 'agent' && 'hidden')}
            data-testid="devbox-panel-agent"
          >
            <DevboxAgent
              connect={connect}
              profiles={profiles}
              overviewCards={cards}
              gateway={gateway}
              actionStatus={status}
              jobs={jobs}
              permissions={permissions}
              events={events}
              busy={busy}
              onAction={onAction}
              onOpenTab={openTab}
              onPermissionReply={onPermissionReply}
              reloadTick={promptTick}
            />
          </div>
        )}

        {mounted.services && (
          <div
            className={cn('flex w-full flex-col gap-4', tab !== 'services' && 'hidden')}
            data-testid="devbox-panel-services"
          >
            <DevboxServices
              connect={connect}
              cards={cards}
              gateway={gateway}
              busy={busy}
              pendingPermissions={permissions.rows.length}
              onAction={onAction}
              onOpenTab={openTab}
              onConfigureMcp={onMcpConfigure}
              onChanged={refreshAll}
            />
          </div>
        )}

        {mounted.projects && (
          <div
            className={cn('flex w-full flex-col gap-4', tab !== 'projects' && 'hidden')}
            data-testid="devbox-panel-projects"
          >
            <DevboxProjects
              connect={connect}
              profiles={profiles}
              overviewCards={cards}
              error={profilesError}
              busy={busy}
              onAction={onAction}
              onRetry={reloadProfiles}
              onChanged={() => {
                reloadProfiles();
                connect.reload();
              }}
              onStarted={() => openTab('agent')}
              onCreate={openNewProject}
              addSignal={addSignal}
              seedSignal={seedSignal}
            />
          </div>
        )}

        {mounted.logs && (
          <div
            className={cn('flex w-full flex-col gap-4 lg:h-full', tab !== 'logs' && 'hidden')}
            data-testid="devbox-panel-logs"
          >
            <DevboxLogs
              events={events}
              recent={status?.recent ?? null}
              error={poll.error}
              onRetry={reloadPoll}
            />
          </div>
        )}
      </div>
    </div>
  );
}

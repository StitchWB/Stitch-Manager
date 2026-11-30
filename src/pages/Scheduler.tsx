import { useMemo, useState, useEffect } from 'react';
import { t, getLocale } from '@/lib/i18n';
import { useSearchParams } from 'react-router-dom';
import {
  Plus,
  Play,
  Pause,
  Trash2,
  Edit,
  Clock,
  Calendar,
  Zap,
  TrendingUp,
  CopyPlus,
  Pencil,
} from 'lucide-react';

import {
  useSchedulerStore,
  startSchedulerStatusPolling,
  stopSchedulerStatusPolling,
  startTaskPolling,
  stopTaskPolling,
} from '../stores/scheduler';
import { TaskType, Schedule } from '../types/generated';
import { CreateTaskModal } from './Scheduler/components/CreateTaskModal';
import { EditTaskModal } from './Scheduler/components/EditTaskModal';
import { SchedulerPrefilledCreateModal } from './Scheduler/components/SchedulerPrefilledCreateModal';
import { TaskExecutionHistory } from './Scheduler/components/TaskExecutionHistory';
import {
  SchedulerTaskForm,
  type SchedulerTaskFormState,
  buildEffectiveConfig,
  buildScheduleFromState,
  buildTaskTypeFromState,
  validateTaskFormState,
} from './Scheduler/components/SchedulerTaskForm';
import { formatDistanceToNow } from 'date-fns';
import { ru as dateFnsRu } from 'date-fns/locale';
import type { SchedulerTemplate } from '../lib/backend/modules/scheduler';
import { useEffectiveAdmin } from '@/hooks/useEffectiveAdmin';
import { formatDateTime } from '@/lib/utils';
import { Button, ConfirmActionButton, EmptyState, GlassCard, IconButton, Modal, PageHeader, ProgressBar, StatCard, StatusBadge, Toggle } from '@/components/ui';

function parseJsonObject(raw: string): Record<string, unknown> {
  try {
    const parsed: unknown = JSON.parse(raw);
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      return parsed as Record<string, unknown>;
    }
    return {};
  } catch {
    return {};
  }
}

function toObject(value: unknown): Record<string, unknown> | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  return value as Record<string, unknown>;
}

function getNumberLike(value: unknown, fallback: number): string {
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  if (typeof value === 'string' && value.trim()) {
    const n = Number(value);
    if (Number.isFinite(n)) return String(n);
  }
  return String(fallback);
}

function toDateTimeLocal(ts: number): string {
  const d = new Date(ts * 1000);
  const pad = (v: number) => String(v).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function defaultTemplateFormState(): SchedulerTaskFormState {
  return {
    name: '',
    description: '',
    taskType: 'scenario',
    scriptPath: 'python/run_scenario_replay.py',
    provider: '',
    profileAlias: '',
    scenarioPath: '',
    composedFlowPath: '',
    composedFlowId: '',
    composedFlowJson: '',
    flowVariablesJson: '{}',
    emailSourceMode: 'none',
    emailSourcePolicy: 'fallback_to_pool',
    emailListRaw: '',
    emailSheetId: '',
    emailSheetColumn: '',
    schedule: {
      scheduleType: 'interval',
      intervalSeconds: '3600',
      hour: '9',
      minute: '0',
      onceDateTime: '',
    },
    reliability: {
      retryEnabled: false,
      retryMaxAttempts: '2',
      retryBackoffSeconds: '60',
      retryBackoffMultiplier: '2',
      retryMaxBackoffSeconds: '3600',
      quietEnabled: false,
      quietStartHour: '23',
      quietStartMinute: '0',
      quietEndHour: '6',
      quietEndMinute: '0',
    },
    configRaw: '{}',
  };
}

const SCHEDULER_FLOW_CACHE_KEY = 'scheduler:currentComposedFlow';

function defaultCreateFormState(): SchedulerTaskFormState {
  return {
    name: t('scheduler.composedFlowTask'),
    taskType: 'composedFlow',
    scriptPath: 'python/run_composed_flow.py',
    provider: '',
    profileAlias: '',
    scenarioPath: '',
    composedFlowPath: '',
    composedFlowId: '',
    composedFlowJson: '',
    flowVariablesJson: '{}',
    emailSourceMode: 'none',
    emailSourcePolicy: 'fallback_to_pool',
    emailListRaw: '',
    emailSheetId: '',
    emailSheetColumn: '',
    schedule: {
      scheduleType: 'interval',
      intervalSeconds: '3600',
      hour: '9',
      minute: '0',
      onceDateTime: '',
    },
    reliability: {
      retryEnabled: false,
      retryMaxAttempts: '2',
      retryBackoffSeconds: '60',
      retryBackoffMultiplier: '2',
      retryMaxBackoffSeconds: '3600',
      quietEnabled: false,
      quietStartHour: '23',
      quietStartMinute: '0',
      quietEndHour: '6',
      quietEndMinute: '0',
    },
    configRaw: '{}',
  };
}

function getPrefilledStateFromCache(): SchedulerTaskFormState | null {
  try {
    const raw = localStorage.getItem(SCHEDULER_FLOW_CACHE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as {
      alias?: unknown;
      flowId?: unknown;
      flowJson?: unknown;
      flowName?: unknown;
    };
    if (!parsed || typeof parsed !== 'object') return null;
    const alias = typeof parsed.alias === 'string' ? parsed.alias : '';
    const flowId = typeof parsed.flowId === 'string' ? parsed.flowId : '';
    const flowJson = typeof parsed.flowJson === 'string' ? parsed.flowJson : '';
    const flowName = typeof parsed.flowName === 'string' ? parsed.flowName : t('scheduler.composedFlowTask');
    if (!alias || !flowJson) return null;

    return {
      ...defaultCreateFormState(),
      name: `${flowName} • ${t('scheduler.scheduledSuffix')}`,
      profileAlias: alias,
      composedFlowId: flowId,
      composedFlowJson: flowJson,
    };
  } catch {
    return null;
  }
}

interface SchedulerProps {
  /**
   * When true, the page-level header is suppressed so the component can be
   * embedded inside another shell (e.g. /automation tab strip). The default
   * `false` preserves the standalone /scheduler behavior.
   */
  embedded?: boolean;
}

export default function Scheduler({ embedded = false }: SchedulerProps = {}) {
  const [searchParams, setSearchParams] = useSearchParams();
  // All scheduler mutations (task CRUD/toggle/run-now, template CRUD,
  // create-from-template, worker start/stop) are admin_only on the backend.
  const isAdmin = useEffectiveAdmin();
  const adminGateTitle = !isAdmin ? t('permissions.requiresAdmin') : undefined;
  const {
    tasks,
    templates,
    templatesLoading,
    isRunning,
    statusError,
    loading,
    fetchTasks,
    fetchTemplates,
    createTemplate,
    updateTemplate,
    deleteTemplate,
    toggleTask,
    deleteTask,
    executeNow,
    startScheduler,
    stopScheduler,
    getSchedulerStatus,
  } = useSchedulerStore();

  const [showCreateModal, setShowCreateModal] = useState(false);
  const [createTaskMode, setCreateTaskMode] = useState<'manual' | 'template'>('manual');
  const [createTaskTemplateId, setCreateTaskTemplateId] = useState<number | null>(null);

  const [editingTask, setEditingTask] = useState<number | null>(null);
  const [viewingHistory, setViewingHistory] = useState<number | null>(null);

  const [templateModalOpen, setTemplateModalOpen] = useState(false);
  const [templateSaving, setTemplateSaving] = useState(false);
  const [templateEditing, setTemplateEditing] = useState<SchedulerTemplate | null>(null);
  const [templateFormState, setTemplateFormState] =
    useState<SchedulerTaskFormState>(defaultTemplateFormState);
  const [templateError, setTemplateError] = useState<string | null>(null);


  const [templateDeleteLoading, setTemplateDeleteLoading] = useState(false);


  const prefilledState = useMemo(
    () => (searchParams.get('prefill') === 'composed' ? getPrefilledStateFromCache() : null),
    [searchParams]
  );

  const closePrefilledModal = () => {
    const params = new URLSearchParams(searchParams);
    params.delete('prefill');
    setSearchParams(params, { replace: true });
  };

  useEffect(() => {
    fetchTasks();
    fetchTemplates();
    getSchedulerStatus();
    startSchedulerStatusPolling();
    startTaskPolling();

    return () => {
      stopSchedulerStatusPolling();
      stopTaskPolling();
    };
  }, [fetchTasks, fetchTemplates, getSchedulerStatus]);

  const handleToggleScheduler = async () => {
    if (isRunning) {
      await stopScheduler();
    } else {
      await startScheduler();
    }
  };

  const handleToggleTask = async (taskId: number, enabled: boolean) => {
    await toggleTask(taskId, enabled);
  };

  const handleDeleteTask = async (taskId: number) => {
    await deleteTask(taskId);
  };

  const handleExecuteNow = async (taskId: number) => {
    await executeNow(taskId);
  };

  const getTaskTypeLabel = (taskType: TaskType): string => {
    switch (taskType.type) {
      case 'registerProvider':
        return t('scheduler.taskTypeRegister', { provider: taskType.provider });
      case 'loginAccount':
        return t('scheduler.taskTypeLoginAccount', { account_id: taskType.accountId });
      case 'refreshToken':
        return t('scheduler.taskTypeRefreshToken', {
          account_id: taskType.accountId ?? taskType.provider ?? '',
        });
      case 'checkinProvider':
        return t('scheduler.taskTypeCheckinProvider');
      case 'refreshTokenPool':
        return t('scheduler.taskTypeRefreshTokenPool');
      case 'customScript':
        return t('scheduler.taskTypeCustomScript', { script_path: taskType.scriptPath });
      default:
        return t('scheduler.unknown');
    }
  };

  const getScheduleLabel = (schedule: Schedule): string => {
    if ('once' in schedule) {
      return t('scheduler.scheduleOnceAt', { time: formatDateTime(schedule.once.timestamp * 1000) });
    }
    if ('interval' in schedule) {
      const hours = Math.floor(schedule.interval.seconds / 3600);
      const minutes = Math.floor((schedule.interval.seconds % 3600) / 60);
      if (hours > 0) {
        return t('scheduler.scheduleEvery', { hours, minutes });
      }
      return t('scheduler.scheduleEveryShort', { minutes });
    }
    if ('daily' in schedule) {
      return t('scheduler.scheduleDailyAt', { time: `${schedule.daily.hour.toString().padStart(2, '0')}:${schedule.daily.minute.toString().padStart(2, '0')}` });
    }
    if ('afterTask' in schedule) {
      return t('scheduler.scheduleAfterTask', { task_id: schedule.afterTask.task_id, delay: schedule.afterTask.delay_seconds });
    }
    return t('scheduler.unknown');
  };

  const getNextRunLabel = (timestamp: number): string => {
    const date = new Date(timestamp * 1000);
    const now = new Date();

    if (date < now) {
      return t('scheduler.pending');
    }

    return formatDistanceToNow(date, {
      addSuffix: true,
      locale: getLocale() === 'ru' ? dateFnsRu : undefined,
    });
  };

  const openCreateTaskModal = (
    mode: 'manual' | 'template' = 'manual',
    templateId: number | null = null
  ) => {
    setCreateTaskMode(mode);
    setCreateTaskTemplateId(templateId);
    setShowCreateModal(true);
  };

  const openCreateTemplate = () => {
    setTemplateEditing(null);
    setTemplateFormState(defaultTemplateFormState());
    setTemplateError(null);
    setTemplateModalOpen(true);
  };

  const openEditTemplate = (tpl: SchedulerTemplate) => {
    setTemplateEditing(tpl);

    const parsed = parseJsonObject(tpl.config || '{}');

    const retry = toObject(parsed.retryPolicy);
    const quiet = toObject(parsed.quietHours);
    const emailSource = toObject(parsed.emailSource);

    const isScenario =
      tpl.taskType.type === 'customScript'
        ? tpl.taskType.scriptPath === 'python/run_scenario_replay.py'
        : true;
    const isComposedFlow =
      tpl.taskType.type === 'customScript'
        ? tpl.taskType.scriptPath === 'python/run_composed_flow.py'
        : false;

    delete parsed.retryPolicy;
    delete parsed.quietHours;
    delete parsed.runtime;

    setTemplateFormState({
      name: tpl.name,
      description: tpl.description ?? '',
      taskType: isScenario ? 'scenario' : isComposedFlow ? 'composedFlow' : 'script',
      scriptPath:
        tpl.taskType.type === 'customScript'
          ? tpl.taskType.scriptPath
          : 'python/run_scenario_replay.py',
      provider: '',
      profileAlias: typeof parsed.alias === 'string' ? parsed.alias : '',
      scenarioPath: typeof parsed.scenarioPath === 'string' ? parsed.scenarioPath : '',
      composedFlowPath:
        typeof parsed.planPath === 'string'
          ? parsed.planPath
          : typeof parsed.flowPath === 'string'
            ? parsed.flowPath
            : '',
      composedFlowId: typeof parsed.flowId === 'string' ? parsed.flowId : '',
      composedFlowJson:
        parsed.flow && typeof parsed.flow === 'object' && !Array.isArray(parsed.flow)
          ? JSON.stringify(parsed.flow, null, 2)
          : typeof parsed.flow === 'string'
            ? parsed.flow
            : '',
      flowVariablesJson:
        parsed.flowInputValues &&
        typeof parsed.flowInputValues === 'object' &&
        !Array.isArray(parsed.flowInputValues)
          ? JSON.stringify(parsed.flowInputValues, null, 2)
          : '{}',
      emailSourceMode: emailSource?.mode === 'googleSheets' ? 'googleSheets' : 'none',
      emailSourcePolicy:
        emailSource &&
        (emailSource.policy === 'strict' ||
          emailSource.policy === 'fallback_to_pool' ||
          emailSource.policy === 'prefer_pool')
          ? (emailSource.policy as SchedulerTaskFormState['emailSourcePolicy'])
          : 'fallback_to_pool',
      emailListRaw:
        parsed.flow &&
        typeof parsed.flow === 'object' &&
        !Array.isArray(parsed.flow) &&
        Array.isArray((parsed.flow as { dataLists?: unknown }).dataLists)
          ? ((
              (
                parsed.flow as { dataLists: Array<{ id?: string; values?: unknown }> }
              ).dataLists.find(item => item.id === 'emails_pool')?.values as unknown[] | undefined
            )
              ?.map(v => String(v))
              .join('\n') ?? '')
          : '',
      emailSheetId:
        emailSource && typeof emailSource.sheetId === 'string' ? emailSource.sheetId : '',
      emailSheetColumn:
        emailSource && typeof emailSource.column === 'string' ? emailSource.column : '',
      schedule: {
        scheduleType:
          'interval' in tpl.schedule ? 'interval' : 'daily' in tpl.schedule ? 'daily' : 'once',
        intervalSeconds:
          'interval' in tpl.schedule ? String(tpl.schedule.interval.seconds) : '3600',
        hour: 'daily' in tpl.schedule ? String(tpl.schedule.daily.hour) : '9',
        minute: 'daily' in tpl.schedule ? String(tpl.schedule.daily.minute) : '0',
        onceDateTime: 'once' in tpl.schedule ? toDateTimeLocal(tpl.schedule.once.timestamp) : '',
      },
      reliability: {
        retryEnabled: Boolean(retry),
        retryMaxAttempts: getNumberLike(retry?.maxAttempts, 2),
        retryBackoffSeconds: getNumberLike(retry?.backoffSeconds, 60),
        retryBackoffMultiplier: getNumberLike(retry?.backoffMultiplier, 2),
        retryMaxBackoffSeconds: getNumberLike(retry?.maxBackoffSeconds, 3600),
        quietEnabled: Boolean(quiet?.enabled),
        quietStartHour: getNumberLike(quiet?.startHour, 23),
        quietStartMinute: getNumberLike(quiet?.startMinute, 0),
        quietEndHour: getNumberLike(quiet?.endHour, 6),
        quietEndMinute: getNumberLike(quiet?.endMinute, 0),
      },
      configRaw: JSON.stringify(parsed, null, 2),
    });

    setTemplateError(null);
    setTemplateModalOpen(true);
  };

  const templateValidationError = validateTaskFormState(templateFormState);
  const templateFormValid = templateValidationError === null;

  const saveTemplate = async () => {
    if (!templateFormState.name.trim()) return;
    setTemplateSaving(true);
    setTemplateError(null);
    try {
      if (!templateFormValid) {
        throw new Error(templateValidationError ?? t('scheduler.templateFormInvalid'));
      }

      if (templateEditing) {
        await updateTemplate({
          ...templateEditing,
          name: templateFormState.name.trim(),
          description: (templateFormState.description ?? '').trim() || null,
          taskType: buildTaskTypeFromState(
            templateFormState.taskType,
            templateFormState.scriptPath,
            templateFormState.provider
          ),
          schedule: buildScheduleFromState(templateFormState.schedule),
          config: JSON.stringify(buildEffectiveConfig(templateFormState), null, 2),
        });
      } else {
        await createTemplate({
          name: templateFormState.name.trim(),
          description: (templateFormState.description ?? '').trim() || null,
          taskType: buildTaskTypeFromState(
            templateFormState.taskType,
            templateFormState.scriptPath,
            templateFormState.provider
          ),
          schedule: buildScheduleFromState(templateFormState.schedule),
          config: JSON.stringify(buildEffectiveConfig(templateFormState), null, 2),
        });
      }
      setTemplateModalOpen(false);
      setTemplateEditing(null);
    } catch (error) {
      setTemplateError(error instanceof Error ? error.message : t('scheduler.failedToSaveTemplate'));
    } finally {
      setTemplateSaving(false);
    }
  };

  // Two-step delete (no confirm modal): first click arms, second deletes.
  const confirmDeleteTemplate = async (tpl: SchedulerTemplate) => {
    setTemplateDeleteLoading(true);
    try {
      await deleteTemplate(tpl.id);
    } finally {
      setTemplateDeleteLoading(false);
    }
  };

  return (
    <div className="h-full flex flex-col bg-vsc-bg">
      {/* Header with Stats — suppressed when embedded inside another page (e.g. /automation) */}
      {!embedded && (
      <div className="border-b border-vsc-border">
        <PageHeader
          icon={<Clock size={18} />}
          title={t('scheduler.pageTitle')}
          description={t('scheduler.pageDescription')}
          actions={
            <div className="flex items-center gap-2">
              <Button
                variant={isRunning ? 'danger' : 'secondary'}
                size="sm"
                onClick={handleToggleScheduler}
                disabled={!isAdmin}
                title={adminGateTitle}
              >
                {isRunning ? (
                  <>
                    <Pause size={14} />
                    {t('scheduler.stopScheduler')}
                  </>
                ) : (
                  <>
                    <Play size={14} />
                    {t('scheduler.startScheduler')}
                  </>
                )}
              </Button>

              <Button
                variant="primary"
                size="sm"
                onClick={() => openCreateTaskModal('manual', null)}
                disabled={!isAdmin}
                title={adminGateTitle}
              >
                <Plus size={14} />
                {t('scheduler.addTask')}
              </Button>
            </div>
          }
        />
        <div className="px-6 pb-4">
        {/* Stats Grid */}
        <div className="grid grid-cols-4 gap-4">
          <StatCard
            icon={<Calendar size={20} />}
            label={t('scheduler.totalTasksLabel')}
            value={tasks.length.toString()}
          />
          <StatCard
            icon={<Zap size={20} />}
            label={t('scheduler.schedulerStatusLabel')}
            value={statusError !== null ? t('scheduler.statusUnknown') : isRunning ? t('scheduler.statusRunning') : t('scheduler.statusStopped')}
          />
          <StatCard
            icon={<TrendingUp size={20} />}
            label={t('scheduler.labelSuccessRate')}
            value={
              tasks.length > 0
                ? `${Math.round(
                    (tasks.reduce((sum: number, t) => sum + t.successCount, 0) /
                      Math.max(
                        tasks.reduce((sum: number, t) => sum + t.runCount, 0),
                        1
                      )) *
                      100
                  )}%`
                : '0%'
            }
          />
          <StatCard
            icon={<Clock size={20} />}
            label={t('scheduler.nextRunLabel')}
            value={
              tasks.filter((t) => t.enabled).length > 0
                ? getNextRunLabel(
                    Math.min(...tasks.filter((t) => t.enabled).map((t) => t.nextRun))
                  )
                : t('scheduler.noNextRun')
            }
          />
          </div>
        </div>
      </div>
      )}

      {/* Tasks List */}
      <div className="flex-1 overflow-auto p-6">
        <div className="mb-6">
          <div className="flex items-center justify-between mb-3">
            <div>
              <div className="text-sm font-semibold text-vsc-text">{t('scheduler.scenarioTemplatesSection')}</div>
              <div className="text-xs text-vsc-text-muted">
                {t('scheduler.scenarioTemplatesDescription')}
              </div>
            </div>
            <div className="flex items-center gap-2">
              <Button
                variant="secondary"
                onClick={openCreateTemplate}
                disabled={!isAdmin}
                title={adminGateTitle}
              >
                <Plus size={16} />
{t('scheduler.newTemplateButton')}
              </Button>
              <Button
                variant="secondary"
                onClick={() => openCreateTaskModal('template', null)}
                disabled={!isAdmin}
                title={adminGateTitle}
              >
                <Plus size={16} />
                {t('scheduler.newFromTemplateButton')}
              </Button>
            </div>
          </div>

          <div>
            {templatesLoading ? (
              <div className="text-vsc-text-muted text-sm">{t('scheduler.loadingTemplates')}</div>
            ) : templates.length === 0 ? (
              <div className="text-vsc-text-muted text-sm">{t('scheduler.noTemplatesYet')}</div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                {templates.map(tpl => (
                  <GlassCard key={tpl.id} className="p-4">
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <div className="text-sm text-vsc-text font-medium truncate">{tpl.name}</div>
                        {tpl.description ? (
                          <div className="text-xs text-vsc-text-muted mt-1 line-clamp-2">
                            {tpl.description}
                          </div>
                        ) : null}
                        <div className="text-xs text-vsc-text-muted mt-2">
                          {getScheduleLabel(tpl.schedule)}
                        </div>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <IconButton
                          title={!isAdmin ? t('permissions.requiresAdmin') : t('scheduler.createTaskFromTemplateTooltip')}
                          disabled={!isAdmin}
                          onClick={() => openCreateTaskModal('template', tpl.id)}
                        >
                          <CopyPlus size={16} />
                        </IconButton>
                        <IconButton
                          title={!isAdmin ? t('permissions.requiresAdmin') : t('scheduler.editTemplateTooltip')}
                          disabled={!isAdmin}
                          onClick={() => openEditTemplate(tpl)}
                        >
                          <Pencil size={16} />
                        </IconButton>
                        <ConfirmActionButton
                          iconOnly
                          title={!isAdmin ? t('permissions.requiresAdmin') : t('scheduler.titleDeleteTemplate')}
                          variant="danger"
                          disabled={!isAdmin}
                          isLoading={templateDeleteLoading}
                          armedLabel={<Trash2 size={16} />}
                          onConfirm={() => void confirmDeleteTemplate(tpl)}
                        >
                          <Trash2 size={16} />
                        </ConfirmActionButton>
                      </div>
                    </div>
                  </GlassCard>
                ))}
              </div>
            )}
          </div>
        </div>

        {loading ? (
          <div className="flex items-center justify-center h-64">
            <div className="text-vsc-text-muted">{t('scheduler.loadingTasks')}</div>
          </div>
        ) : tasks.length === 0 ? (
          <EmptyState
            icon={Clock}
            title={t('scheduler.noScheduledTasks')}
            description={t('scheduler.noScheduledTasksDescription')}
          />
        ) : (
          <div className="space-y-4">
            {tasks.map((task) => {
              const successRate = task.runCount > 0 ? (task.successCount / task.runCount) * 100 : 0;

              return (
                <GlassCard key={task.id} className="p-4 hover:border-vsc-blue/30 transition-all">
                  <div className="flex items-start justify-between">
                    <div className="flex-1">
                      <div className="flex items-center gap-3 mb-3">
                        <Toggle
                          label=""
                          checked={task.enabled}
                          onChange={enabled => handleToggleTask(task.id, enabled)}
                          disabled={!isAdmin}
                          tooltip={adminGateTitle}
                        />
                        <h3 className="text-sm font-semibold text-vsc-text">{task.name}</h3>
                        <StatusBadge status={task.enabled ? 'active' : 'inactive'} withDot />
                        {task.lastError && <StatusBadge status="error" withDot />}
                      </div>

                      <div className="grid grid-cols-3 gap-4 text-sm mb-3">
                        <div>
                          <span className="text-vsc-text-muted">{t('scheduler.taskTypeLabel')}</span>
                          <span className="ml-2 text-vsc-text font-medium">
                            {getTaskTypeLabel(task.taskType)}
                          </span>
                        </div>
                        <div>
                          <span className="text-vsc-text-muted">{t('scheduler.scheduleLabel')}</span>
                          <span className="ml-2 text-vsc-text font-medium">
                            {getScheduleLabel(task.schedule)}
                          </span>
                        </div>
                        <div>
                          <span className="text-vsc-text-muted">{t('scheduler.nextRunValueLabel')}</span>
                          <span className="ml-2 text-vsc-blue font-medium">
                            {getNextRunLabel(task.nextRun)}
                          </span>
                        </div>
                      </div>

                      {/* Progress Bar for Success Rate */}
                      {task.runCount > 0 && (
                        <div className="mb-3">
                          <ProgressBar
                            value={successRate}
                            variant={
                              successRate > 80 ? 'success' : successRate > 50 ? 'warning' : 'danger'
                            }
                            showLabel
label={t('scheduler.successRateLabel')}
                          />
                        </div>
                      )}

                      {/* Stats */}
                      <div className="flex items-center gap-4 text-sm">
                        <div className="flex items-center gap-1">
                          <span className="text-vsc-green">{t('scheduler.successMark')} {task.successCount}</span>
                        </div>
                        <div className="flex items-center gap-1">
                          <span className="text-vsc-red">{t('scheduler.errorMark')} {task.errorCount}</span>
                        </div>
                        <div className="flex items-center gap-1">
                          <span className="text-vsc-text-muted">{t('scheduler.totalRuns')}: {task.runCount}</span>
                        </div>
                        {task.lastRun && (
                          <div className="flex items-center gap-1">
                            <span className="text-vsc-text-muted">
                              {t('scheduler.lastRunLabel')}:{' '}
                              {formatDistanceToNow(new Date(task.lastRun * 1000), {
                                addSuffix: true,
                                locale: getLocale() === 'ru' ? dateFnsRu : undefined,
                              })}
                            </span>
                          </div>
                        )}
                      </div>

                      {task.lastError && (
                        <div className="mt-3 p-2 bg-vsc-red/10 border border-vsc-red/20 rounded text-xs text-vsc-red">
                          {task.lastError}
                        </div>
                      )}
                    </div>

                    <div className="flex items-center gap-2 ml-4">
                      <IconButton
                        onClick={() => handleExecuteNow(task.id)}
                        title={!isAdmin ? t('permissions.requiresAdmin') : t('scheduler.titleRunNow')}
                        disabled={!isAdmin}
                      >
                        <Play size={16} />
                      </IconButton>
                      <IconButton onClick={() => setViewingHistory(task.id)} title={t('scheduler.titleViewHistory')}>
                        <Clock size={16} />
                      </IconButton>
                      <IconButton
                        onClick={() => setEditingTask(task.id)}
                        title={!isAdmin ? t('permissions.requiresAdmin') : t('scheduler.titleEdit')}
                        disabled={!isAdmin}
                      >
                        <Edit size={16} />
                      </IconButton>
                      <ConfirmActionButton
                        iconOnly
                        title={!isAdmin ? t('permissions.requiresAdmin') : t('scheduler.titleDelete')}
                        variant="danger"
                        disabled={!isAdmin}
                        armedLabel={<Trash2 size={16} />}
                        onConfirm={() => void handleDeleteTask(task.id)}
                      >
                        <Trash2 size={16} />
                      </ConfirmActionButton>
                    </div>
                  </div>
                </GlassCard>
              );
            })}
          </div>
        )}
      </div>

      {/* Modals */}
      {showCreateModal && (
        <CreateTaskModal
          onClose={() => setShowCreateModal(false)}
          initialMode={createTaskMode}
          initialTemplateId={createTaskTemplateId}
        />
      )}

      {prefilledState ? (
        <SchedulerPrefilledCreateModal
          isOpen={Boolean(prefilledState)}
          initialState={prefilledState}
          onClose={closePrefilledModal}
        />
      ) : null}

      {editingTask !== null && (
        <EditTaskModal taskId={editingTask} onClose={() => setEditingTask(null)} />
      )}

      {viewingHistory !== null && (
        <TaskExecutionHistory taskId={viewingHistory} onClose={() => setViewingHistory(null)} />
      )}

      <Modal
        isOpen={templateModalOpen}
        onClose={() => setTemplateModalOpen(false)}
        title={templateEditing ? t('scheduler.editTemplateTitle') : t('scheduler.newTemplateTitle')}
        size="lg"
        footer={
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setTemplateModalOpen(false)}>
              {t('common.cancel')}
            </Button>
            <Button
              variant="primary"
              onClick={() => void saveTemplate()}
              isLoading={templateSaving}
              disabled={!templateFormState.name.trim() || !templateFormValid}
            >
              {templateEditing ? t('scheduler.saveButton') : t('scheduler.createButton')}
            </Button>
          </div>
        }
      >
        <div className="space-y-4">
          {templateError ? (
            <div className="rounded-md border border-vsc-red/30 bg-vsc-red/10 px-3 py-2 text-xs text-vsc-red">
              {templateError}
            </div>
          ) : null}

          <SchedulerTaskForm
            state={templateFormState}
            onChange={setTemplateFormState}
            showDescription
          />
        </div>
      </Modal>

    </div>
  );
}

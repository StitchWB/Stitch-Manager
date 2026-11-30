import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowRight,
  Check,
  Copy,
  Eye,
  EyeOff,
  Lock,
  Play,
  Plus,
  Power,
  RefreshCw,
  X,
} from 'lucide-react';
import { Alert } from '@/components/ui/Alert';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { IconButton } from '@/components/ui/IconButton';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { Select } from '@/components/ui/Select';
import { Textarea } from '@/components/ui/Textarea';
import { Tooltip } from '@/components/ui/Tooltip';
import { askConfirm } from '@/components/ui/ConfirmDialogHost';
import { appToast } from '@/lib/observability/toast';
import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import {
  devboxActionSucceeded,
  devboxAgentPrompt,
  devboxIngressControl,
  devboxStackStart,
  devboxVitalValue,
  type DevboxAccepted,
  type DevboxActionStatus,
  type DevboxAgentPrompt as DevboxAgentPromptPayload,
  type DevboxAgentPromptReady,
  type DevboxOverviewGateway,
  type DevboxProfileRow,
  type DevboxVitalCard,
} from '@/lib/backend/modules/devbox';
import { DevboxSection } from './DevboxSection';
import type { DevboxTab } from './useDevboxConnect';

const STALE_COMMAND_RE = /method not found|-32601/i;

const STACK_START_CMD = 'stack_start';

const STALE_ROTATION_CMDS = new Set([
  'issue_tokens',
  'ingress_control',
  STACK_START_CMD,
  'stack_down',
  'profile_use',
]);

const TASK_DRAFT_KEY = 'devbox.taskDraft';

function draftKey(profile: string): string {
  return `${TASK_DRAFT_KEY}:${profile || 'none'}`;
}

function readTaskDraft(key: string): string {
  try {
    return localStorage.getItem(key) ?? '';
  } catch {
    return '';
  }
}

function writeTaskDraft(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    return;
  }
}

const COPY_FLASH_MS = 2000;
const INGRESS_RETRY_MS = 3000;
const INGRESS_RETRY_LIMIT = 10;

type ConnectionMode = 'sandbox' | 'remote';

const AGENT_CLIENTS: ReadonlyArray<readonly [string, string]> = [
  ['claude-code', 'Claude Code'],
  ['opencode', 'OpenCode'],
  ['codex', 'Codex'],
  ['cursor', 'Cursor'],
  ['vscode', 'VS Code'],
  ['cline', 'Cline'],
  ['roo', 'Roo'],
  ['gemini', 'Gemini'],
  ['zed', 'Zed'],
  ['factory', 'Factory'],
  ['kiro', 'Kiro'],
  ['windsurf', 'Windsurf'],
];

function finishedMs(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined || value === '') return null;
  if (typeof value === 'number' && Number.isFinite(value)) return value * 1000;
  if (typeof value === 'string') {
    const asNumber = Number(value);
    if (value.trim() !== '' && Number.isFinite(asNumber)) return asNumber * 1000;
    const parsed = Date.parse(value);
    return Number.isNaN(parsed) ? null : parsed;
  }
  return null;
}

function cardUp(cards: DevboxVitalCard[] | null, id: string): boolean {
  const value = devboxVitalValue(cards, id);
  return value === 'up' || value === 'on' || value === 'true';
}

function readyFromCards(cards: DevboxVitalCard[] | null): DevboxAgentPromptReady {
  const profile = devboxVitalValue(cards, 'profile');
  const runner = devboxVitalValue(cards, 'runner');
  return {
    profile:
      profile !== null && !['', '—', '-', 'none', 'down', 'off'].includes(profile),
    bridge: cardUp(cards, 'bridge'),
    ingress: cardUp(cards, 'ingress'),
    runner:
      runner === 'up' || runner === 'on' || runner === 'true'
        ? 'up'
        : runner === 'down' || runner === 'false'
          ? 'down'
          : 'off',
  };
}

export interface DevboxPromptProps {
  profiles: DevboxProfileRow[] | null;
  overviewCards: DevboxVitalCard[] | null;
  gateway?: DevboxOverviewGateway | null;
  actionStatus: DevboxActionStatus | null;
  onAction: (action: Promise<DevboxAccepted>) => void;
  onOpenTab: (tab: DevboxTab) => void;
  reloadTick?: number;
}

type PromptTab = 'editor' | 'prompt';

export function DevboxPrompt({
  profiles,
  overviewCards,
  gateway = null,
  actionStatus,
  onAction,
  onOpenTab,
  reloadTick = 0,
}: DevboxPromptProps) {
  const draftProfileName = profiles?.find(row => row.active)?.name ?? '';
  const taskDraftKey = draftKey(draftProfileName);
  const [data, setData] = useState<DevboxAgentPromptPayload | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [revealed, setRevealed] = useState(false);
  const [mode, setMode] = useState<ConnectionMode>('sandbox');
  const [tab, setTab] = useState<PromptTab>('editor');
  const [manualCopy, setManualCopy] = useState(false);
  const [acceptanceOpen, setAcceptanceOpen] = useState(false);
  const [task, setTask] = useState(() => readTaskDraft(taskDraftKey));
  const [acceptance, setAcceptance] = useState('');
  const [client, setClient] = useState('universal');
  const [copied, setCopied] = useState<{ at: number; fingerprint: string } | null>(null);
  const [copyFlash, setCopyFlash] = useState(false);
  const revealedRef = useRef(false);
  const taskRef = useRef(task);
  const acceptanceRef = useRef('');
  const clientRef = useRef('universal');
  const flashTimerRef = useRef<number | null>(null);
  const loadSeqRef = useRef(0);

  useEffect(() => {
    const stored = readTaskDraft(taskDraftKey);
    taskRef.current = stored;
    setTask(stored);
  }, [taskDraftKey]);

  const load = useCallback((reveal: boolean) => {
    const seq = ++loadSeqRef.current;
    devboxAgentPrompt({
      task: taskRef.current,
      acceptance: acceptanceRef.current,
      reveal,
      client: clientRef.current,
    })
      .then(result => {
        if (seq !== loadSeqRef.current) return;
        setData(result);
        setError(null);
        setRevealed(reveal);
        revealedRef.current = reveal;
      })
      .catch((err: unknown) => {
        if (seq !== loadSeqRef.current) return;
        setError(err instanceof Error ? err.message : String(err));
      });
  }, []);

  useEffect(() => {
    load(false);
  }, [load]);

  useEffect(() => {
    if (reloadTick > 0) load(revealedRef.current);
  }, [reloadTick, load]);

  useEffect(
    () => () => {
      if (flashTimerRef.current !== null) window.clearTimeout(flashTimerRef.current);
    },
    [],
  );

  const cardReady = useMemo(() => readyFromCards(overviewCards), [overviewCards]);
  const ready = useMemo(() => data?.ready ?? cardReady, [data, cardReady]);

  const cardSignature = `${cardReady.profile}|${cardReady.bridge}|${cardReady.ingress}|${cardReady.runner}`;
  const cardSignatureRef = useRef(cardSignature);
  useEffect(() => {
    if (cardSignatureRef.current === cardSignature) return;
    cardSignatureRef.current = cardSignature;
    load(revealedRef.current);
  }, [cardSignature, load]);

  const wasBusyRef = useRef(false);
  const busy = actionStatus?.busy === true;
  useEffect(() => {
    if (wasBusyRef.current && !busy) load(revealedRef.current);
    wasBusyRef.current = busy;
  }, [busy, load]);

  const ingressUrlPending = cardReady.ingress && !ready.ingress;
  const ingressRetryRef = useRef(0);
  useEffect(() => {
    if (!ingressUrlPending) {
      ingressRetryRef.current = 0;
      return;
    }
    if (ingressRetryRef.current >= INGRESS_RETRY_LIMIT) return;
    ingressRetryRef.current += 1;
    const timer = window.setTimeout(() => load(revealedRef.current), INGRESS_RETRY_MS);
    return () => window.clearTimeout(timer);
  }, [ingressUrlPending, data, load]);

  const activeProfileName = useMemo(
    () => (Array.isArray(profiles) ? profiles.find(row => row.active)?.name ?? '' : ''),
    [profiles],
  );

  const blockingLabels = [
    ready.profile ? null : t('devboxPage.promptChipProfile'),
    ready.bridge ? null : t('devboxPage.promptChipStack'),
    ready.ingress ? null : t('devboxPage.promptChipIngress'),
  ].filter((label): label is string => label !== null);
  const copyDisabled = blockingLabels.length > 0;

  const gatewayDown =
    gateway !== null &&
    gateway.enabled &&
    gateway.exposed_mcps.length > 0 &&
    gateway.up === false;

  const recent = actionStatus?.recent;
  const stale = useMemo(() => {
    if (copied === null || !Array.isArray(recent)) return false;
    return recent.some(
      action =>
        STALE_ROTATION_CMDS.has(action.cmd) &&
        devboxActionSucceeded(action) &&
        (finishedMs(action.finishedAt) ?? Number.NEGATIVE_INFINITY) > copied.at,
    );
  }, [recent, copied]);

  const starting =
    actionStatus?.busy === true && actionStatus.current?.cmd === STACK_START_CMD;
  const lastStart = useMemo(() => {
    if (!Array.isArray(recent)) return null;
    for (let index = recent.length - 1; index >= 0; index -= 1) {
      if (recent[index].cmd === STACK_START_CMD) return recent[index];
    }
    return null;
  }, [recent]);
  const startFailed =
    !starting && lastStart !== null && !devboxActionSucceeded(lastStart) && !ready.bridge;
  const rawStartOutput = lastStart?.payload?.output;
  const startOutput =
    startFailed && typeof rawStartOutput === 'string'
      ? rawStartOutput.trim().split(/\r?\n/).slice(-6).join('\n')
      : '';
  const startSteps = [
    { id: 'profile', label: t('devboxPage.startStepProfile'), done: ready.profile, failed: false },
    { id: 'stack', label: t('devboxPage.startStepStack'), done: ready.bridge, failed: startFailed },
    { id: 'ingress', label: t('devboxPage.startStepIngress'), done: ready.ingress, failed: false },
  ];

  const flashCopied = () => {
    setCopyFlash(true);
    if (flashTimerRef.current !== null) window.clearTimeout(flashTimerRef.current);
    flashTimerRef.current = window.setTimeout(() => setCopyFlash(false), COPY_FLASH_MS);
  };

  const copy = async () => {
    let payload: DevboxAgentPromptPayload;
    try {
      payload = await devboxAgentPrompt({ task, acceptance, reveal: true, client });
    } catch {
      appToast.error(t('pluginUi.actionFailed'));
      return;
    }
    try {
      await navigator.clipboard.writeText(payload.prompt);
      setCopied({ at: Date.now(), fingerprint: payload.prompt });
      setManualCopy(false);
      flashCopied();
      appToast.success(t('pluginUi.copied'));
    } catch {
      appToast.error(t('pluginUi.actionFailed'));
      setData(payload);
      setRevealed(true);
      revealedRef.current = true;
      setTab('prompt');
      setManualCopy(true);
    }
  };

  const errorText =
    error !== null && STALE_COMMAND_RE.test(error) ? t('devboxPage.handoffErrorStale') : error;

  const clientOptions = [
    { value: 'universal', label: t('devboxPage.promptClientUniversal') },
    ...AGENT_CLIENTS.map(([value, label]) => ({ value, label })),
  ];

  const clientHint =
    client === 'universal'
      ? t('devboxPage.promptHintUniversal')
      : t('devboxPage.promptHintClient', {
          client: clientOptions.find(option => option.value === client)?.label ?? client,
        });

  const copyButton = (
    <Button
      variant="primary"
      size="sm"
      disabled={copyDisabled}
      className={cn(
        copyFlash &&
          'border-emerald-500/40 bg-emerald-500/15 text-emerald-200 hover:border-emerald-400/60 hover:bg-emerald-500/25 hover:text-white',
        copyDisabled && 'opacity-50',
      )}
      leftIcon={copyFlash ? <Check size={14} /> : <Copy size={14} />}
      data-testid="devbox-prompt-copy"
      onClick={() => void copy()}
    >
      {copyFlash ? t('devboxPage.promptCopied') : t('devboxPage.promptCopy')}
    </Button>
  );

  const alertPlate = (testId: string, text: string) => (
    <div className="shrink-0 self-start" data-testid={testId}>
      <Alert variant="warning" message={text} />
    </div>
  );

  const blockingMessage = starting
    ? t('devboxPage.promptStackStarting')
    : !ready.profile
      ? t('devboxPage.promptProfileMissing')
      : !ready.bridge
        ? t('devboxPage.promptStackDownWarning')
        : t('devboxPage.promptIngressDownWarning');

  const blockingAlert = (
    <div className="flex shrink-0 flex-col gap-1 self-start" data-testid="devbox-prompt-stack-warning">
      <Alert
        variant="warning"
        message={blockingMessage}
        actions={
          <>
            {!ready.bridge && !starting && (
              <Button
                size="xs"
                variant="outline"
                leftIcon={<Power size={12} />}
                data-testid="devbox-prompt-alert-stack-start"
                onClick={() => onAction(devboxStackStart(activeProfileName, false))}
              >
                {t('devboxPage.promptChipStackStart')}
              </Button>
            )}
              {ready.bridge && !ready.ingress && (
                <Button
                  size="xs"
                  variant="outline"
                  leftIcon={<Play size={12} />}
                  data-testid="devbox-prompt-alert-ingress-up"
onClick={() =>
                  void askConfirm({
                    title: t('devboxPage.controlIngressOn'),
                    message: t('devboxPage.tipIngress'),
                    confirmText: t('common.confirm'),
                    cancelText: t('common.cancel'),
                    variant: 'warning',
                  }).then(confirmed => {
                    if (confirmed) onAction(devboxIngressControl('up'));
                  })
                }
                >
                  {t('devboxPage.promptChipIngressUp')}
                </Button>
              )}
          </>
        }
      />
      {(starting || startFailed) && (
        <div className="flex flex-col gap-1" data-testid="devbox-prompt-start-progress">
          <div className="flex flex-wrap items-center gap-2 text-2xs">
            {startSteps.map((step, index) => (
              <span key={step.id} className="flex items-center gap-1">
                {index > 0 && <span className="text-amber-200/50">→</span>}
                <span
                  className={
                    step.failed
                      ? 'text-red-300'
                      : step.done
                        ? 'text-emerald-300'
                        : 'text-amber-200'
                  }
                >
                  {step.failed ? (
                    <X size={10} aria-hidden />
                  ) : step.done ? (
                    <Check size={10} aria-hidden />
                  ) : (
                    <RefreshCw size={10} className="animate-spin" aria-hidden />
                  )}
                  {step.label}
                </span>
              </span>
            ))}
            {startFailed && (
              <span className="text-red-300" data-testid="devbox-prompt-start-failure">
                {t('devboxPage.startFailedTitle', { code: String(lastStart?.exit ?? '?') })}
              </span>
            )}
          </div>
          {startOutput !== '' && (
            <pre
              className="max-h-24 overflow-auto whitespace-pre-wrap break-all rounded bg-black/20 px-2 py-1 font-mono text-2xs text-red-200"
              data-testid="devbox-prompt-start-output"
            >
              {startOutput}
            </pre>
          )}
        </div>
      )}
    </div>
  );

  return (
    <DevboxSection
      title={t('devboxPage.sectionPrompt')}
      error={errorText}
      onRetry={() => load(revealedRef.current)}
      testId="devbox-prompt"
      className="flex min-h-full flex-col"
      bodyClassName="flex min-h-0 flex-1 flex-col"
      actions={
        <IconButton
          size="sm"
          variant="ghost"
          aria-label={t('common.refresh')}
          tooltip={t('devboxPage.tipRefreshPrompt')}
          data-testid="devbox-prompt-refresh"
          onClick={() => load(revealedRef.current)}
        >
          <RefreshCw size={14} />
        </IconButton>
      }
    >
      {data !== null && error === null && (
        <div className="flex min-h-0 flex-1 flex-col gap-3">
          <div
            className="flex shrink-0 flex-wrap items-center gap-2"
            data-testid="devbox-prompt-mode"
          >
            <span className="text-2xs uppercase tracking-wider text-slate-400">
              {t('devboxPage.promptModeLabel')}
            </span>
            <SegmentedControl
              size="sm"
              value={mode}
              onChange={value => setMode(value === 'remote' ? 'remote' : 'sandbox')}
              options={[
                { value: 'sandbox', label: t('devboxPage.promptModeSandbox') },
                { value: 'remote', label: t('devboxPage.promptModeRemote') },
              ]}
            />
          </div>

          {mode === 'remote' ? (
            <div className="flex flex-col gap-3" data-testid="devbox-remote-panel">
              <Alert
                variant="info"
                message={t('devboxPage.promptRemoteMoved')}
                className="shrink-0"
              />
              <Button
                size="sm"
                variant="secondary"
                leftIcon={<ArrowRight size={14} />}
                className="self-start"
                data-testid="devbox-remote-open-connect"
                onClick={() => onOpenTab('connect')}
              >
                {t('devboxPage.servicesOpenConnect')}
              </Button>
              {copyDisabled ? blockingAlert : null}
            </div>
          ) : (
            <div className="flex min-h-0 flex-1 flex-col gap-3">
              <div
                className="flex shrink-0 flex-wrap items-center gap-2"
                data-testid="devbox-prompt-tabs"
              >
                <span className="text-2xs uppercase tracking-wider text-slate-400">
                  {t('devboxPage.promptTabLabel')}
                </span>
                <SegmentedControl
                  size="sm"
                  value={tab}
                  onChange={value => setTab(value === 'prompt' ? 'prompt' : 'editor')}
                  options={[
                    { value: 'editor', label: t('devboxPage.promptTabEditor') },
                    { value: 'prompt', label: t('devboxPage.promptTabPrompt') },
                  ]}
                />
              </div>
              {tab === 'editor' ? (
                <div className="flex min-h-0 flex-1 flex-col gap-3">
                  <Select
                    label={t('devboxPage.promptClientLabel')}
                    options={clientOptions}
                    value={client}
                    containerClassName="shrink-0"
                    data-testid="devbox-prompt-client"
                    onValueChange={value => {
                      clientRef.current = value;
                      setClient(value);
                      load(false);
                    }}
                  />

                  <Textarea
                    value={task}
                    placeholder={t('devboxPage.promptTaskPlaceholder')}
                    data-testid="devbox-prompt-task"
                    containerClassName="min-h-0"
                    shellClassName="flex flex-col"
                    className="min-h-[200px] max-h-[420px] resize-y overflow-y-auto placeholder:text-slate-400"
                    onChange={e => {
                      taskRef.current = e.target.value;
                      setTask(e.target.value);
                      writeTaskDraft(taskDraftKey, e.target.value);
                    }}
                    onKeyDown={e => {
                      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                        e.preventDefault();
                        if (!copyDisabled) void copy();
                      }
                    }}
                  />

                  {task.trim() !== '' && (
                    <span
                      className="text-2xs text-slate-500"
                      data-testid="devbox-prompt-draft-saved"
                    >
                      {t('devboxPage.promptDraftSaved')}
                    </span>
                  )}

                  {acceptanceOpen && (
                    <div
                      className="shrink-0 overflow-hidden rounded-lg border border-white/10 bg-white/[0.02]"
                      data-testid="devbox-prompt-acceptance-panel"
                    >
                      <div className="border-b border-white/[0.06] px-2.5 py-1.5 text-xs font-medium text-slate-300">
                        {t('devboxPage.promptCriteriaHeader')}
                      </div>
                      <Textarea
                        rows={3}
                        className="min-h-0 text-xs placeholder:text-slate-400"
                        shellClassName="rounded-none border-0 bg-transparent"
                        value={acceptance}
                        placeholder={t('devboxPage.promptAcceptancePlaceholder')}
                        data-testid="devbox-prompt-acceptance"
                        onChange={e => {
                          acceptanceRef.current = e.target.value;
                          setAcceptance(e.target.value);
                        }}
                      />
                    </div>
                  )}

                  {copyDisabled
                    ? blockingAlert
                    : ready.runner === 'down'
                      ? alertPlate(
                          'devbox-prompt-runner-warning',
                          t('devboxPage.promptRunnerDownHint'),
                        )
                      : null}

                  {gatewayDown
                    ? alertPlate(
                        'devbox-prompt-gateway-warning',
                        t('devboxPage.gatewayWarnChip'),
                      )
                    : null}
                </div>
              ) : (
                <div className="flex min-h-0 flex-1 flex-col gap-2">
                  <div className="flex shrink-0 flex-wrap items-center gap-2">
                    {data.masked && (
                      <Badge
                        variant="info"
                        size="sm"
                        className="normal-case tracking-normal"
                        data-testid="devbox-prompt-preview-locked"
                      >
                        <Lock size={12} aria-hidden />
                        {t('devboxPage.promptPreviewLocked')}
                      </Badge>
                    )}
                    {manualCopy && (
                      <span className="text-xs text-red-300" data-testid="devbox-prompt-manual-copy">
                        {t('devboxPage.promptManualCopy')}
                      </span>
                    )}
                  </div>
                  <pre
                    data-testid="devbox-prompt-preview"
                    className="min-h-0 flex-1 overflow-auto rounded-lg border border-white/10 bg-black/40 p-3 font-mono text-xs text-slate-300 whitespace-pre-wrap break-words"
                  >
                    {data.prompt}
                  </pre>
                </div>
              )}
            </div>
          )}

          {mode === 'sandbox' && stale && (
            <span
              className="text-xs text-amber-300 shrink-0"
              data-testid="devbox-prompt-stale"
            >
              {t('devboxPage.promptStale')}
            </span>
          )}

          <div
            className="flex min-w-0 flex-wrap items-start justify-between gap-3"
            data-testid="devbox-prompt-footer"
          >
            {mode === 'sandbox' ? (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    size="xs"
                    variant={acceptanceOpen ? 'secondary' : 'ghost'}
                    leftIcon={acceptanceOpen ? <X size={12} /> : <Plus size={12} />}
                    data-testid="devbox-prompt-acceptance-toggle"
                    onClick={() => setAcceptanceOpen(v => !v)}
                  >
                    {acceptanceOpen
                      ? t('devboxPage.promptCriteriaClose')
                      : t('devboxPage.promptCriteria')}
                  </Button>
                  <Button
                    size="xs"
                    variant="ghost"
                    leftIcon={revealed ? <EyeOff size={14} /> : <Eye size={14} />}
                    data-testid="devbox-prompt-reveal"
                    onClick={() => load(!revealed)}
                  >
{revealed ? t('devboxPage.promptHideTokens') : t('devboxPage.promptRevealTokens')}
                  </Button>
                </div>
                <div className="flex min-w-0 flex-col items-end gap-1">
                  <span
                    className="max-w-[min(320px,100%)] text-right text-xs text-slate-300"
                    data-testid="devbox-prompt-step2"
                  >
                    {t('devboxPage.promptStep2')}
                  </span>
                  {copyDisabled ? (
                    <Tooltip
                      content={t('devboxPage.promptBlockedTip', {
                        fix: blockingLabels.join(' · '),
                      })}
                    >
                      {copyButton}
                    </Tooltip>
                  ) : (
                    copyButton
                  )}
                  <span
                    className="max-w-[min(320px,100%)] text-right text-2xs text-slate-500"
                    data-testid="devbox-prompt-hint"
                  >
                    {clientHint}
                  </span>
                </div>
              </>
            ) : null}
          </div>
        </div>
      )}
    </DevboxSection>
  );
}

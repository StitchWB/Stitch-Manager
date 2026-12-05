import { useMemo, useState } from 'react';
import { Check, Copy, Loader2, Play, Sparkles } from 'lucide-react';
import { Button } from '@/components/ui/Button';
import { GlassCard } from '@/components/ui/GlassCard';
import { appToast } from '@/lib/observability/toast';
import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import {
  devboxAgentPrompt,
  devboxStackStart,
  type DevboxAccepted,
  type DevboxActionStatus,
  type DevboxEventRow,
  type DevboxJobRow,
  type DevboxObserved,
  type DevboxVitalCard,
} from '@/lib/backend/modules/devbox';
import {
  readDevboxAcceptanceDraft,
  readDevboxClientDraft,
  readDevboxTaskDraft,
} from './DevboxPrompt';
import { stackVitalState } from './state';
import type { UseDevboxConnectResult } from './useDevboxConnect';

const RECENT_ACTIVITY_MS = 10 * 60 * 1000;
const AGENT_ACTIVITY_KINDS = new Set([
  'tool_call',
  'mcp_request',
  'mcp_response',
  'permission_request',
  'job',
]);

export type DevboxHeroState = 'unknown' | 'stopped' | 'starting' | 'ready' | 'working';

function epochMs(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined || value === '') return null;
  if (typeof value === 'number' && Number.isFinite(value)) {
    return value < 10_000_000_000 ? value * 1000 : value;
  }
  if (typeof value === 'string') {
    const asNumber = Number(value);
    if (value.trim() !== '' && Number.isFinite(asNumber)) {
      return asNumber < 10_000_000_000 ? asNumber * 1000 : asNumber;
    }
    const parsed = Date.parse(value);
    return Number.isNaN(parsed) ? null : parsed;
  }
  return null;
}

function relativeTime(ms: number, now: number): string {
  const delta = Math.max(0, now - ms);
  const minutes = Math.floor(delta / 60_000);
  if (minutes < 1) return t('time.justNow');
  if (minutes < 60) return t('time.minutesAgo', { count: minutes });
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return t('time.hoursAgo', { count: hours });
  return t('time.daysAgo', { count: Math.floor(hours / 24) });
}

function outputLines(payload: Record<string, unknown> | null | undefined): string[] {
  if (payload === null || payload === undefined) return [];
  const direct = ['output', 'stdout', 'tail', 'log']
    .map(key => payload[key])
    .find((value): value is string => typeof value === 'string' && value.trim() !== '');
  if (direct !== undefined) {
    return direct.trim().split(/\r?\n/).filter(line => line.trim() !== '').slice(-4);
  }
  const lines = payload.lines;
  if (Array.isArray(lines)) {
    return lines.filter((line): line is string => typeof line === 'string' && line.trim() !== '').slice(-4);
  }
  return [];
}

export interface DevboxHeroStateInput {
  cards: DevboxVitalCard[] | null;
  actionStatus: DevboxActionStatus | null;
  jobs: DevboxObserved<DevboxJobRow> | null;
  events: DevboxEventRow[];
  sessionStale: boolean;
  busy: boolean;
  pollError: string | null;
  now?: number;
}

export function resolveDevboxHeroState({
  cards,
  actionStatus,
  jobs,
  events,
  sessionStale,
  busy,
  pollError,
  now = Date.now(),
}: DevboxHeroStateInput): { state: DevboxHeroState; lastActivityAt: number | null } {
  const activityTimes: number[] = [];
  for (const job of jobs?.rows ?? []) {
    const at = epochMs(job.startedAt);
    if (at !== null) activityTimes.push(at);
  }
  for (const event of events) {
    if (!AGENT_ACTIVITY_KINDS.has(String(event.kind ?? ''))) continue;
    const at = epochMs(event.ts);
    if (at !== null) activityTimes.push(at);
  }
  const lastActivityAt = activityTimes.length > 0 ? Math.max(...activityTimes) : null;

  if (pollError !== null || cards === null) return { state: 'unknown', lastActivityAt };
  if (busy || actionStatus?.busy === true) return { state: 'starting', lastActivityAt };

  const stackState = stackVitalState(cards);
  if (stackState !== 'healthy') return { state: 'stopped', lastActivityAt };

  const hasRunningJob = (jobs?.rows ?? []).some(row => row.status === 'running');
  const hasRecentActivity =
    hasRunningJob || (lastActivityAt !== null && now - lastActivityAt <= RECENT_ACTIVITY_MS);
  if (!sessionStale && hasRecentActivity) return { state: 'working', lastActivityAt };
  return { state: 'ready', lastActivityAt };
}

export interface DevboxHeroProps {
  connect: UseDevboxConnectResult;
  cards: DevboxVitalCard[] | null;
  actionStatus: DevboxActionStatus | null;
  jobs: DevboxObserved<DevboxJobRow> | null;
  events: DevboxEventRow[];
  busy: boolean;
  pollError: string | null;
  onAction: (action: Promise<DevboxAccepted>) => void;
}

export function DevboxHero({
  connect,
  cards,
  actionStatus,
  jobs,
  events,
  busy,
  pollError,
  onAction,
}: DevboxHeroProps) {
  const [copying, setCopying] = useState(false);
  const [copied, setCopied] = useState(false);
  const sessionStale = connect.handoffStale || connect.connectionStale;
  const { state, lastActivityAt } = resolveDevboxHeroState({
    cards,
    actionStatus,
    jobs,
    events,
    sessionStale,
    busy,
    pollError,
  });

  const currentOutput = useMemo(
    () => outputLines(actionStatus?.current?.payload ?? null),
    [actionStatus],
  );

  const start = () => {
    if (connect.activeProfile === '') return;
    onAction(devboxStackStart(connect.activeProfile, false));
  };

  const copyInstruction = async () => {
    if (copying) return;
    setCopying(true);
    try {
      const payload = await devboxAgentPrompt({
        task: readDevboxTaskDraft(connect.activeProfile),
        acceptance: readDevboxAcceptanceDraft(connect.activeProfile),
        reveal: true,
        client: readDevboxClientDraft(connect.activeProfile),
      });
      await navigator.clipboard.writeText(payload.prompt);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
      appToast.success(t('pluginUi.copied'));
    } catch {
      appToast.error(t('pluginUi.actionFailed'));
    } finally {
      setCopying(false);
    }
  };

  const isStopped = state === 'stopped';
  const isWorking = state === 'working';

  return (
    <GlassCard
      className={cn(
        'p-5 sm:p-6',
        isWorking && 'border-emerald-500/25 bg-emerald-500/[0.04]',
        isStopped && 'border-white/10',
      )}
      data-testid="devbox-hero"
      data-state={state}
    >
      {state === 'unknown' && (
        <div className="flex items-center gap-3" data-testid="devbox-hero-unknown">
          <Loader2 size={20} className="animate-spin text-slate-400" aria-hidden />
          <div>
            <h2 className="text-lg font-semibold text-white">{t('devboxPage.heroUnknownTitle')}</h2>
            <p className="text-sm text-slate-400">{t('devboxPage.heroUnknownSub')}</p>
          </div>
        </div>
      )}

      {state === 'stopped' && (
        <div className="flex flex-col items-start gap-4" data-testid="devbox-hero-stopped">
          <div>
            <h2 className="text-xl font-semibold text-white">{t('devboxPage.heroStoppedTitle')}</h2>
            <p className="mt-1 text-sm text-slate-400">{t('devboxPage.heroStoppedSub')}</p>
          </div>
          <Button
            size="lg"
            variant="primary"
            disabled={busy || connect.activeProfile === ''}
            leftIcon={<Play size={18} />}
            data-testid="devbox-hero-start"
            onClick={start}
          >
            {t('devboxPage.heroStart')}
          </Button>
        </div>
      )}

      {state === 'starting' && (
        <div className="flex flex-col gap-3" data-testid="devbox-hero-starting">
          <div className="flex items-center gap-3">
            <Loader2 size={22} className="animate-spin text-indigo-300" aria-hidden />
            <div>
              <h2 className="text-xl font-semibold text-white">{t('devboxPage.heroStartingTitle')}</h2>
              <p className="text-sm text-slate-400">{t('devboxPage.heroStartingSub')}</p>
            </div>
          </div>
          {currentOutput.length > 0 && (
            <div className="rounded-lg border border-white/10 bg-black/20 px-3 py-2" data-testid="devbox-hero-start-lines">
              {currentOutput.map((line, index) => (
                <div key={`${line}-${index}`} className="truncate font-mono text-2xs text-slate-400">
                  {line}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {state === 'ready' && (
        <div className="flex flex-col items-start gap-4" data-testid="devbox-hero-ready">
          <div>
            <h2 className="text-xl font-semibold text-white">{t('devboxPage.heroReadyTitle')}</h2>
            <p className="mt-1 text-sm text-slate-400">{t('devboxPage.heroReadySub')}</p>
          </div>
          <Button
            size="lg"
            variant="primary"
            disabled={copying}
            leftIcon={
              copying ? (
                <Loader2 size={18} className="animate-spin" />
              ) : copied ? (
                <Check size={18} />
              ) : (
                <Copy size={18} />
              )
            }
            data-testid="devbox-hero-copy"
            onClick={() => void copyInstruction()}
          >
            {copied ? t('devboxPage.heroCopied') : t('devboxPage.heroCopy')}
          </Button>
        </div>
      )}

      {state === 'working' && (
        <div className="flex flex-col gap-3" data-testid="devbox-hero-working">
          <div className="flex items-center gap-3">
            <span className="flex h-10 w-10 items-center justify-center rounded-full bg-emerald-500/15 text-emerald-300">
              <Sparkles size={20} aria-hidden />
            </span>
            <div>
              <h2 className="text-xl font-semibold text-emerald-100">{t('devboxPage.heroWorkingTitle')}</h2>
              <p className="text-sm text-slate-400" data-testid="devbox-hero-last-activity">
                {lastActivityAt === null
                  ? t('devboxPage.heroWorkingNow')
                  : t('devboxPage.heroLastActivity', { time: relativeTime(lastActivityAt, Date.now()) })}
              </p>
            </div>
          </div>
          <details className="group text-xs text-slate-500" data-testid="devbox-hero-details">
            <summary className="cursor-pointer select-none text-slate-400 transition-colors hover:text-slate-200">
              {t('devboxPage.heroTechnicalDetails')}
            </summary>
            <div className="mt-2 flex flex-col gap-1 rounded-lg border border-white/10 bg-white/[0.02] p-3 font-mono text-2xs">
              <span>{t('devboxPage.heroDetailProject', { value: connect.activeProfile || '—' })}</span>
              <span className="break-all">{connect.resolvedUrl || t('devboxPage.overviewEndpointMissing')}</span>
              <span>
                {connect.latency === null
                  ? '—'
                  : t('devboxPage.overviewLatencyValue', { ms: connect.latency })}
              </span>
            </div>
          </details>
        </div>
      )}
    </GlassCard>
  );
}

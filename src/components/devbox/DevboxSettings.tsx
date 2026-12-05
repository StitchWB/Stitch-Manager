import { useEffect, useState, type ReactNode } from 'react';
import {
  Activity,
  CheckCircle2,
  ChevronDown,
  FileText,
  KeyRound,
  Loader2,
  Plug,
  RefreshCw,
  ShieldAlert,
  Stethoscope,
} from 'lucide-react';
import { Button } from '@/components/ui/Button';
import { GlassCard } from '@/components/ui/GlassCard';
import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import {
  devboxRunDoctor,
  type DevboxAccepted,
  type DevboxEventRow,
  type DevboxOverviewGateway,
  type DevboxRecentAction,
  type DevboxVitalCard,
} from '@/lib/backend/modules/devbox';
import { DevboxConnect } from './DevboxConnect';
import { DevboxLogs } from './DevboxLogs';
import { DevboxServices } from './DevboxServices';
import { DevboxTokens } from './DevboxTokens';
import { humanizeDevboxError } from './humanError';
import type { DevboxTab, UseDevboxConnectResult } from './useDevboxConnect';

function relativeCheckedTime(checkedAt: number): string {
  const delta = Math.max(0, Date.now() - checkedAt);
  const minutes = Math.floor(delta / 60_000);
  if (minutes < 1) return t('time.justNow');
  if (minutes < 60) return t('time.minutesAgo', { count: minutes });
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return t('time.hoursAgo', { count: hours });
  return t('time.daysAgo', { count: Math.floor(hours / 24) });
}

interface SettingsDisclosureProps {
  title: string;
  icon: ReactNode;
  testId: string;
  defaultExpanded?: boolean;
  children: ReactNode;
}

function SettingsDisclosure({
  title,
  icon,
  testId,
  defaultExpanded = false,
  children,
}: SettingsDisclosureProps) {
  const [expanded, setExpanded] = useState(defaultExpanded);

  useEffect(() => {
    if (defaultExpanded) setExpanded(true);
  }, [defaultExpanded]);

  return (
    <GlassCard className="overflow-hidden" data-testid={testId}>
      <button
        type="button"
        className="flex w-full items-center justify-between gap-3 p-4 text-left transition-colors hover:bg-white/[0.02]"
        data-testid={`${testId}-toggle`}
        aria-expanded={expanded}
        onClick={() => setExpanded(value => !value)}
      >
        <span className="flex min-w-0 items-center gap-3">
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white/[0.05]">
            {icon}
          </span>
          <span className="truncate text-sm font-semibold text-white">{title}</span>
        </span>
        <ChevronDown
          size={18}
          className={cn('shrink-0 text-slate-400 transition-transform', expanded && 'rotate-180')}
          aria-hidden
        />
      </button>
      {expanded && <div className="border-t border-white/[0.06] p-4">{children}</div>}
    </GlassCard>
  );
}

export interface DevboxSettingsProps {
  connect: UseDevboxConnectResult;
  cards: DevboxVitalCard[] | null;
  gateway: DevboxOverviewGateway | null;
  events: DevboxEventRow[];
  recent: DevboxRecentAction[] | null;
  busy: boolean;
  pendingPermissions: number;
  pollError: string | null;
  onAction: (action: Promise<DevboxAccepted>) => void;
  onOpenTab: (tab: DevboxTab) => void;
  onConfigureMcp: () => void;
  onChanged: () => void;
  onRetryPoll: () => void;
}

export function DevboxSettings({
  connect,
  cards,
  gateway,
  events,
  recent,
  busy,
  pendingPermissions,
  pollError,
  onAction,
  onOpenTab,
  onConfigureMcp,
  onChanged,
  onRetryPoll,
}: DevboxSettingsProps) {
  const [logsAutoOpen, setLogsAutoOpen] = useState(false);
  const checkedAt = connect.probe?.checkedAt ?? null;
  const probeError =
    connect.probeResult !== null && typeof connect.probeResult.error === 'string'
      ? connect.probeResult.error
      : '';
  const problem = probeError !== '' ? humanizeDevboxError(probeError) : connect.blockedReason;
  const failing =
    connect.pathHealth === 'failed' || (connect.probeResult?.ok === false && !connect.probeStale);

  let healthText: string;
  let healthTone: 'ok' | 'checking' | 'problem' | 'unknown';
  if (connect.checking) {
    healthText = t('devboxPage.settingsHealthChecking');
    healthTone = 'checking';
  } else if (connect.probeOk) {
    healthText = t('devboxPage.settingsHealthOk', {
      time: checkedAt === null ? t('time.justNow') : relativeCheckedTime(checkedAt),
    });
    healthTone = 'ok';
  } else if (failing) {
    healthText = t('devboxPage.settingsHealthProblem', {
      reason: problem ?? t('devboxPage.settingsHealthUnknownReason'),
    });
    healthTone = 'problem';
  } else {
    healthText = t('devboxPage.settingsHealthUnchecked');
    healthTone = 'unknown';
  }

  const HealthIcon =
    healthTone === 'ok'
      ? CheckCircle2
      : healthTone === 'checking'
        ? Loader2
        : healthTone === 'problem'
          ? ShieldAlert
          : Activity;

  return (
    <div className="flex flex-col gap-4" data-testid="devbox-settings">
      <GlassCard className="p-4" data-testid="devbox-settings-health">
        <div className="flex flex-wrap items-center gap-3">
          <HealthIcon
            size={18}
            className={cn(
              'shrink-0',
              healthTone === 'ok' && 'text-emerald-300',
              healthTone === 'checking' && 'animate-spin text-indigo-300',
              healthTone === 'problem' && 'text-amber-300',
              healthTone === 'unknown' && 'text-slate-400',
            )}
            aria-hidden
          />
          <span className="min-w-0 flex-1 text-sm text-slate-200" data-testid="devbox-settings-health-text">
            {healthText}
          </span>
          <Button
            size="xs"
            variant="secondary"
            disabled={connect.checking}
            leftIcon={<RefreshCw size={12} className={cn(connect.checking && 'animate-spin')} />}
            data-testid="devbox-settings-check"
            onClick={() => void connect.runCheck()}
          >
            {t('devboxPage.settingsCheck')}
          </Button>
        </div>
      </GlassCard>

      <SettingsDisclosure
        title={t('devboxPage.settingsSectionConnection')}
        icon={<Plug size={16} className="text-indigo-300" />}
        testId="devbox-settings-connection"
        defaultExpanded={failing}
      >
        <DevboxConnect connect={connect} busy={busy} showTokens={false} showChecks={false} />
      </SettingsDisclosure>

      <SettingsDisclosure
        title={t('devboxPage.settingsSectionTokens')}
        icon={<KeyRound size={16} className="text-amber-300" />}
        testId="devbox-settings-tokens"
      >
        <DevboxTokens connect={connect} busy={busy} />
      </SettingsDisclosure>

      <SettingsDisclosure
        title={t('devboxPage.settingsSectionServices')}
        icon={<Plug size={16} className="text-indigo-300" />}
        testId="devbox-settings-services"
      >
        <DevboxServices
          connect={connect}
          cards={cards}
          gateway={gateway}
          busy={busy}
          pendingPermissions={pendingPermissions}
          onAction={onAction}
          onOpenTab={onOpenTab}
          onConfigureMcp={onConfigureMcp}
          onChanged={onChanged}
          embedded
        />
      </SettingsDisclosure>

      <SettingsDisclosure
        title={t('devboxPage.settingsSectionDiagnostics')}
        icon={<Stethoscope size={16} className="text-emerald-300" />}
        testId="devbox-settings-diagnostics"
      >
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-white/10 bg-white/[0.02] p-3">
          <span className="text-2xs text-slate-400">{t('devboxPage.settingsDoctorHint')}</span>
          <Button
            size="xs"
            variant="secondary"
            disabled={busy}
            leftIcon={<Stethoscope size={12} />}
            data-testid="devbox-settings-doctor"
            onClick={() => {
              setLogsAutoOpen(true);
              onAction(devboxRunDoctor());
            }}
          >
            {t('devboxPage.controlDoctor')}
          </Button>
        </div>
      </SettingsDisclosure>

      <SettingsDisclosure
        title={t('devboxPage.settingsSectionLogs')}
        icon={<FileText size={16} className="text-slate-300" />}
        testId="devbox-settings-logs"
        defaultExpanded={logsAutoOpen}
      >
        <DevboxLogs events={events} recent={recent} error={pollError} onRetry={onRetryPoll} />
      </SettingsDisclosure>
    </div>
  );
}

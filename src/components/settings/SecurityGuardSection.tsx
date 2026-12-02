import { useEffect, useState } from 'react';
import { RefreshCw, ShieldCheck } from 'lucide-react';
import { toast } from 'sonner';
import { Button, Input, Select, Toggle } from '@/components/ui';
import { useEffectiveAdmin } from '@/hooks/useEffectiveAdmin';
import { listen, type UnlistenFn } from '@/lib/events';
import { errorMessage } from '@/lib/errorText';
import {
  formatParamsReviewValue,
  isPlainParamsReviewObject,
} from '@/lib/securityGuard/paramsReview';
import { notifySecurityGuardDeferred } from '@/lib/securityGuard/deferred';
import { useAuthStore } from '@/stores/auth';
import {
  approveSecurityGuardAction,
  getSecurityGuardStatus,
  getSecurityPosture,
  listSecurityGuardEvents,
  listSecurityGuardPending,
  rejectSecurityGuardAction,
  setSecurityGuardOperatorPassword,
  updateSecurityGuardConfig,
  type SecurityGuardApproval,
  type SecurityGuardConfig,
  type SecurityGuardEvent,
  type SecurityGuardMode,
  type SecurityPosture,
} from '@/lib/backend/modules/securityGuard';
import { t } from '@/lib/i18n';

function formatApprovalAge(createdAt: string): string {
  const created = new Date(createdAt).getTime();
  if (!Number.isFinite(created)) return t('time.justNow');
  const minutes = Math.max(0, Math.floor((Date.now() - created) / 60_000));
  if (minutes < 1) return t('time.justNow');
  if (minutes < 60) return t('time.minutesAgo', { count: minutes });
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return t('time.hoursAgo', { count: hours });
  return t('time.daysAgo', { count: Math.floor(hours / 24) });
}

function formatDateTime(value?: string): string | null {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date.toLocaleString();
}

function ApprovalParamsReview({ approval }: { approval: SecurityGuardApproval }) {
  if (approval.paramsReview == null) return null;
  const entries = isPlainParamsReviewObject(approval.paramsReview)
    ? Object.entries(approval.paramsReview).filter(([key]) => !key.startsWith('_caller_'))
    : [];

  return (
    <div className="space-y-1.5">
      <div className="text-[10px] font-medium uppercase tracking-wider text-slate-500">
        {t('settings.securityGuard.reviewParameters')}
      </div>
      {approval.paramsReviewParseFailed && (
        <div className="rounded border border-amber-500/20 bg-amber-500/[0.05] px-2 py-1 text-[10px] text-amber-200">
          {t('settings.securityGuard.paramsReviewParseFailed')}
        </div>
      )}
      {entries.length > 0 ? (
        <div className="overflow-hidden rounded border border-white/10 bg-black/30" data-testid="params-review-structured">
          {entries.map(([key, value]) => {
            const rendered = formatParamsReviewValue(value);
            const multiline = rendered.includes('\n') || rendered.length > 100;
            return (
              <div key={key} className="grid gap-1 border-b border-white/5 px-2 py-1.5 last:border-0 md:grid-cols-[180px_minmax(0,1fr)]">
                <span className="font-mono text-[10px] text-slate-500 break-all">{key}</span>
                {multiline ? (
                  <pre className="max-h-32 overflow-auto whitespace-pre-wrap break-all font-mono text-[10px] leading-relaxed text-slate-300">{rendered}</pre>
                ) : (
                  <span className="font-mono text-[10px] text-slate-300 break-all">{rendered}</span>
                )}
              </div>
            );
          })}
        </div>
      ) : (
        <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-all rounded border border-white/10 bg-black/30 px-2 py-1 font-mono text-[10px] leading-relaxed text-slate-300">
          {formatParamsReviewValue(approval.paramsReview)}
        </pre>
      )}
      {approval.paramsReviewRaw && (
        <details className="rounded border border-white/5 bg-black/20 px-2 py-1">
          <summary className="cursor-pointer select-none text-[10px] text-slate-500 hover:text-slate-300">
            {t('settings.securityGuard.rawReviewJson')}
          </summary>
          <pre className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap break-all font-mono text-[10px] leading-relaxed text-slate-400">
            {approval.paramsReviewRaw}
          </pre>
        </details>
      )}
    </div>
  );
}

export function SecurityGuardSection() {
  const [mode, setMode] = useState<SecurityGuardMode>('monitor');
  const [notifyUi, setNotifyUi] = useState(true);
  const [notifyLog, setNotifyLog] = useState(true);
  const [minSeverity, setMinSeverity] = useState<SecurityGuardConfig['minSeverity']>('medium');
  const [events, setEvents] = useState<SecurityGuardEvent[]>([]);
  const [pendingApprovals, setPendingApprovals] = useState<SecurityGuardApproval[]>([]);
  const [requiresOperatorProof, setRequiresOperatorProof] = useState(false);
  const [operatorProofConfigured, setOperatorProofConfigured] = useState(false);
  const [operatorProofSource, setOperatorProofSource] = useState<'dedicated' | 'account' | 'none'>('none');
  const [posture, setPosture] = useState<SecurityPosture | null>(null);
  const [operatorPasswords, setOperatorPasswords] = useState<Record<string, string>>({});
  const [configOperatorPassword, setConfigOperatorPassword] = useState('');
  const [currentOperatorPassword, setCurrentOperatorPassword] = useState('');
  const [newOperatorPassword, setNewOperatorPassword] = useState('');
  const [confirmOperatorPassword, setConfirmOperatorPassword] = useState('');
  const [resolutionNotice, setResolutionNotice] = useState<{
    status: 'approved' | 'rejected';
    command: string;
    retryCommand?: boolean;
    expiresAt?: string;
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const isAdmin = useEffectiveAdmin();
  const authUser = useAuthStore(state => state.user);

  async function refreshGuardData() {
    try {
      const [nextEvents, nextPending] = await Promise.all([
        listSecurityGuardEvents(12),
        listSecurityGuardPending(20),
      ]);
      setEvents(nextEvents);
      setPendingApprovals(nextPending);
    } catch (error) {
      console.error('Failed to load security guard events:', error);
    }
  }

  async function refreshGuardConfig() {
    try {
      const cfg = await getSecurityGuardStatus();
      setMode(cfg.mode);
      setNotifyUi(cfg.notifyUi);
      setNotifyLog(cfg.notifyLog);
      setMinSeverity(cfg.minSeverity);
      setRequiresOperatorProof(cfg.requiresOperatorProof === true);
      setOperatorProofConfigured(cfg.operatorProofConfigured === true);
      setOperatorProofSource(cfg.operatorProofSource || (cfg.operatorProofConfigured ? 'account' : 'none'));
    } catch (error) {
      console.error('Failed to load security guard config:', error);
    }
    try {
      setPosture(await getSecurityPosture());
    } catch (error) {
      console.error('Failed to load deployment security posture:', error);
    }
  }

  useEffect(() => {
    const refreshTimer = window.setTimeout(() => {
      void refreshGuardConfig();
      void refreshGuardData();
    }, 0);
    return () => {
      window.clearTimeout(refreshTimer);
    };
  }, []);

  useEffect(() => {
    let disposed = false;
    const unlisteners: UnlistenFn[] = [];
    const subscribe = async (eventName: string) => {
      const unlisten = await listen(eventName, () => {
        void refreshGuardData();
      });
      if (disposed) unlisten();
      else unlisteners.push(unlisten);
    };
    void subscribe('security.guard.approval_requested');
    void subscribe('security.guard.approval_resolved');
    return () => {
      disposed = true;
      for (const unlisten of unlisteners) unlisten();
    };
  }, []);

  const save = async (patch: Parameters<typeof updateSecurityGuardConfig>[0]) => {
    if (!isAdmin) return;
    setBusy(true);
    try {
      const needsInlineProof = mode !== 'alarm';
      const cfg = await updateSecurityGuardConfig({
        ...patch,
        operatorPassword: needsInlineProof && configOperatorPassword ? configOperatorPassword : undefined,
      });
      setConfigOperatorPassword('');
      setMode(cfg.mode);
      setNotifyUi(cfg.notifyUi);
      setNotifyLog(cfg.notifyLog);
      setMinSeverity(cfg.minSeverity);
      setPosture(current => current ? { ...current, guardMode: cfg.mode } : current);
    } catch (error) {
      if (notifySecurityGuardDeferred(error)) {
        await refreshGuardData();
      } else {
        toast.error(t('settings.securityGuard.saveFailed'), { description: errorMessage(error, t('settings.securityGuard.saveFailed')) });
      }
      await refreshGuardConfig();
    } finally {
      setBusy(false);
    }
  };

  const resolveApproval = async (approval: SecurityGuardApproval, action: 'approve' | 'reject') => {
    setBusy(true);
    try {
      const operatorPassword = requiresOperatorProof ? operatorPasswords[approval.id] : undefined;
      if (requiresOperatorProof && !operatorPassword) return;
      if (action === 'approve') {
        const result = await approveSecurityGuardAction(approval.id, operatorPassword || undefined);
        setOperatorPasswords(current => ({ ...current, [approval.id]: '' }));
        setResolutionNotice({
          status: 'approved',
          command: approval.command,
          retryCommand: result.retryCommand,
          expiresAt: result.approval?.expiresAt,
        });
        const deadline = formatDateTime(result.approval?.expiresAt);
        toast.success(t('settings.securityGuard.actionApproved'), {
          description: deadline
            ? `${t('settings.securityGuard.actionApprovedDescription', { command: approval.command })} ${t('settings.securityGuard.approvedRetryUntil', { time: deadline })}`
            : t('settings.securityGuard.actionApprovedDescription', { command: approval.command }),
        });
      } else {
        await rejectSecurityGuardAction(approval.id, operatorPassword || undefined);
        setOperatorPasswords(current => ({ ...current, [approval.id]: '' }));
        setResolutionNotice({ status: 'rejected', command: approval.command });
        toast.success(t('settings.securityGuard.actionRejected'));
      }
      await refreshGuardData();
    } catch (error) {
      toast.error(t('settings.securityGuard.approvalResolveFailed'), { description: errorMessage(error, t('settings.securityGuard.approvalResolveFailed')) });
    } finally {
      setBusy(false);
    }
  };

  const bootstrapOperatorPassword = async () => {
    if (!newOperatorPassword) return;
    if (newOperatorPassword !== confirmOperatorPassword) {
      toast.error(t('settings.securityGuard.operatorPasswordMismatch'));
      return;
    }
    if (operatorProofConfigured && !currentOperatorPassword) return;
    setBusy(true);
    try {
      await setSecurityGuardOperatorPassword(
        newOperatorPassword,
        operatorProofConfigured ? currentOperatorPassword : undefined,
      );
      setNewOperatorPassword('');
      setConfirmOperatorPassword('');
      setCurrentOperatorPassword('');
      toast.success(t('settings.securityGuard.operatorPasswordSaved'));
      await refreshGuardConfig();
    } catch (error) {
      toast.error(t('settings.securityGuard.operatorPasswordSaveFailed'), { description: errorMessage(error, t('settings.securityGuard.operatorPasswordSaveFailed')) });
    } finally {
      setBusy(false);
    }
  };

  if (!isAdmin) return null;

  const modeOptions = [
    { value: 'off', label: t('settings.securityGuard.modeOff') },
    { value: 'monitor', label: t('settings.securityGuard.modeMonitor') },
    { value: 'alarm', label: t('settings.securityGuard.modeAlarm') },
  ];
  const severityOptions = [
    { value: 'low', label: t('settings.securityGuard.severityLow') },
    { value: 'medium', label: t('settings.securityGuard.severityMedium') },
    { value: 'high', label: t('settings.securityGuard.severityHigh') },
    { value: 'critical', label: t('settings.securityGuard.severityCritical') },
  ];

  const canUseOperatorForm = operatorProofConfigured || Boolean(authUser);
  const yesNo = (value: boolean) => value ? t('common.yes') : t('common.no');
  const operatorPasswordsMatch = newOperatorPassword === confirmOperatorPassword;
  const operatorPanelTitle =
    operatorProofSource === 'dedicated'
      ? t('settings.securityGuard.operatorRotationTitle')
      : operatorProofSource === 'account'
        ? t('settings.securityGuard.operatorAccountProofTitle')
        : t('settings.securityGuard.operatorSetupTitle');
  const operatorPanelDescription =
    operatorProofSource === 'dedicated'
      ? t('settings.securityGuard.operatorRotationDescription')
      : operatorProofSource === 'account'
        ? t('settings.securityGuard.operatorAccountProofDescription')
        : t('settings.securityGuard.operatorSetupDescription');

  return (
    <div id="security-guard" className="rounded-lg border border-white/10 bg-white/[0.02] p-4 space-y-4 scroll-mt-4">
      <div className="flex items-center gap-3">
        <div className="w-9 h-9 rounded-lg bg-emerald-500/15 border border-emerald-500/30 flex items-center justify-center shrink-0">
          <ShieldCheck className="w-4 h-4 text-emerald-300" />
        </div>
        <div>
          <h4 className="text-sm font-medium text-slate-200">{t('settings.securityGuard.title')}</h4>
          <p className="text-xs text-slate-500 leading-relaxed">
            {t('settings.securityGuard.description')}
          </p>
        </div>
      </div>
      {posture && (
        <div className="rounded-md border border-sky-500/20 bg-sky-500/[0.04] p-3 space-y-2" data-testid="security-posture">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-medium text-sky-200">{t('settings.securityGuard.postureTitle')}</span>
            <span className="rounded border border-sky-500/30 px-1.5 py-0.5 font-mono text-[10px] text-sky-100">
              {posture.profile}
            </span>
          </div>
          <div className="grid gap-2 text-[11px] md:grid-cols-3">
            <div>
              <div className="text-slate-500">{t('settings.securityGuard.postureBind')}</div>
              <div className="font-mono text-slate-300">{posture.bindHost || '—'} · {posture.bindExposure}</div>
            </div>
            <div>
              <div className="text-slate-500">{t('settings.securityGuard.postureAuth')}</div>
              <div className="text-slate-300">
                {t('settings.securityGuard.postureAuthValue', {
                  required: yesNo(posture.authRequired),
                  enabled: yesNo(posture.authEnabled),
                })}
              </div>
            </div>
            <div>
              <div className="text-slate-500">{t('settings.securityGuard.postureDesktopTrust')}</div>
              <div className="text-slate-300">{yesNo(posture.desktopTrustActive)}</div>
            </div>
            <div>
              <div className="text-slate-500">{t('settings.securityGuard.postureProxyTrust')}</div>
              <div className="text-slate-300">
                {posture.proxyTrust.scope} · {t('settings.securityGuard.postureProxyCount', { count: posture.proxyTrust.cidrCount })}
              </div>
            </div>
            <div>
              <div className="text-slate-500">{t('settings.securityGuard.postureOperatorSecret')}</div>
              <div className="text-slate-300">{yesNo(posture.operatorSecretConfigured)}</div>
            </div>
            <div>
              <div className="text-slate-500">{t('settings.securityGuard.postureGuardMode')}</div>
              <div className="text-slate-300">{posture.guardMode}</div>
            </div>
          </div>
          {posture.warnings.length > 0 ? (
            <div className="space-y-1" data-testid="security-posture-warnings">
              <div className="text-[10px] font-medium uppercase tracking-wider text-amber-400">
                {t('settings.securityGuard.postureWarnings')}
              </div>
              {posture.warnings.map(warning => (
                <div key={warning.code} className="rounded border border-amber-500/15 bg-black/20 px-2 py-1 text-[11px] text-amber-100/90">
                  <span className="mr-2 font-mono text-[10px] text-amber-300">{warning.code}</span>
                  {warning.message}
                </div>
              ))}
            </div>
          ) : (
            <div className="text-[11px] text-emerald-300">{t('settings.securityGuard.postureNoWarnings')}</div>
          )}
        </div>
      )}
      <div className="rounded-md border border-amber-500/20 bg-amber-500/[0.04] p-3 space-y-2">
        <div className="text-xs font-medium text-amber-200">{operatorPanelTitle}</div>
        <div className="text-xs text-slate-500 leading-relaxed">{operatorPanelDescription}</div>
        {!canUseOperatorForm && (
          <div className="rounded border border-white/10 bg-black/20 px-2 py-1.5 text-xs text-slate-400 leading-relaxed">
            {t('settings.securityGuard.operatorSetupNetworkHint')}
          </div>
        )}
        {canUseOperatorForm && (
          <>
            <div className="flex flex-wrap items-end gap-2">
              {operatorProofConfigured && (
                <Input
                  type="password"
                  value={currentOperatorPassword}
                  placeholder={t('settings.securityGuard.currentOperatorPasswordPrompt')}
                  containerClassName="w-64"
                  disabled={busy}
                  autoComplete="current-password"
                  onChange={event => setCurrentOperatorPassword(event.target.value)}
                />
              )}
              <Input
                type="password"
                value={newOperatorPassword}
                placeholder={t('settings.securityGuard.newOperatorPasswordPrompt')}
                containerClassName="w-72"
                disabled={busy}
                autoComplete="new-password"
                onChange={event => setNewOperatorPassword(event.target.value)}
              />
              <Input
                type="password"
                value={confirmOperatorPassword}
                placeholder={t('settings.securityGuard.confirmOperatorPasswordPrompt')}
                containerClassName="w-64"
                disabled={busy}
                autoComplete="new-password"
                onChange={event => setConfirmOperatorPassword(event.target.value)}
              />
              <Button
                size="xs"
                variant="secondary"
                disabled={
                  busy ||
                  newOperatorPassword.length < 8 ||
                  !operatorPasswordsMatch ||
                  (operatorProofConfigured && !currentOperatorPassword)
                }
                onClick={() => void bootstrapOperatorPassword()}
              >
                {operatorProofSource === 'dedicated'
                  ? t('settings.securityGuard.rotateOperatorPassword')
                  : t('settings.securityGuard.setOperatorPassword')}
              </Button>
            </div>
            {!operatorPasswordsMatch && (
              <div className="text-[11px] text-amber-300">
                {t('settings.securityGuard.operatorPasswordMismatch')}
              </div>
            )}
          </>
        )}
      </div>
      {operatorProofConfigured && mode !== 'alarm' && (
        <Input
          type="password"
          label={t('settings.securityGuard.configOperatorPasswordPrompt')}
          value={configOperatorPassword}
          containerClassName="max-w-96"
          disabled={busy}
          autoComplete="current-password"
          onChange={event => setConfigOperatorPassword(event.target.value)}
        />
      )}
      <div className="grid gap-3 md:grid-cols-3 md:items-center">
        <Select
          label={t('settings.securityGuard.mode')}
          value={mode}
          options={modeOptions}
          disabled={busy}
          onValueChange={value => {
            void save({ mode: value as SecurityGuardMode });
          }}
        />
        <Toggle
          label={t('settings.securityGuard.notifyUi')}
          checked={notifyUi}
          disabled={busy}
          onChange={value => {
            void save({ notifyUi: value });
          }}
        />
        <Toggle
          label={t('settings.securityGuard.notifyLog')}
          checked={notifyLog}
          disabled={busy}
          onChange={value => {
            void save({ notifyLog: value });
          }}
        />
      </div>
      <Select
        label={t('settings.securityGuard.recordedSeverity')}
        containerClassName="max-w-56"
        value={minSeverity}
        options={severityOptions}
        disabled={busy}
        onValueChange={value => {
          void save({ minSeverity: value as SecurityGuardConfig['minSeverity'] });
        }}
      />
      <div className="space-y-2">
        <span className="text-xs font-medium text-slate-400">{t('settings.securityGuard.pendingApprovals')}</span>
        {resolutionNotice && (
          <div className={`rounded-md border px-3 py-2 text-xs leading-relaxed ${resolutionNotice.status === 'approved' ? 'border-emerald-500/20 bg-emerald-500/[0.05] text-emerald-200' : 'border-white/10 bg-black/20 text-slate-400'}`}>
            {resolutionNotice.status === 'approved'
              ? t('settings.securityGuard.actionApprovedDescription', { command: resolutionNotice.command })
              : `${t('settings.securityGuard.actionRejected')}: ${resolutionNotice.command}`}
            {resolutionNotice.status === 'approved' && resolutionNotice.retryCommand && formatDateTime(resolutionNotice.expiresAt) && (
              <span className="block mt-1 text-emerald-100/80">
                {t('settings.securityGuard.approvedRetryUntil', { time: formatDateTime(resolutionNotice.expiresAt) as string })}
              </span>
            )}
          </div>
        )}
        {pendingApprovals.length === 0 ? (
          <div className="rounded-md border border-white/5 bg-black/10 px-3 py-2 text-xs text-slate-500">
            {t('settings.securityGuard.noPendingApprovals')}
          </div>
        ) : (
          <div className="max-h-64 overflow-y-auto rounded-md border border-amber-500/15 bg-amber-500/[0.03] divide-y divide-white/5">
            {pendingApprovals.map(approval => (
              <div key={approval.id} className="px-3 py-2 text-xs space-y-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className={`font-medium ${approval.severity === 'critical' ? 'text-red-300' : 'text-amber-300'}`}>
                    {approval.severity}
                  </span>
                  <span className="text-slate-200">{approval.command}</span>
                  <span className="rounded border border-amber-500/20 px-1.5 py-0.5 text-[10px] text-amber-200">
                    {t('settings.securityGuard.approvalState')}: {approval.status}
                  </span>
                  <span className="text-[10px] text-slate-500">
                    {t('settings.securityGuard.pendingFor', { age: formatApprovalAge(approval.createdAt) })}
                  </span>
                  {approval.lastSeenAt && approval.lastSeenAt !== approval.createdAt && formatDateTime(approval.lastSeenAt) && (
                    <span className="text-[10px] text-slate-600">
                      {t('settings.securityGuard.lastSeen', { time: formatDateTime(approval.lastSeenAt) as string })}
                    </span>
                  )}
                  <span className="ml-auto text-slate-600">{new Date(approval.createdAt).toLocaleString()}</span>
                </div>
                {(approval.callerUsername || approval.callerUserId != null || approval.callerRole) && (
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-slate-500">
                    <span className="text-slate-400">{t('settings.securityGuard.requestedBy')}</span>
                    {approval.callerUsername && <span className="text-slate-300">{approval.callerUsername}</span>}
                    {approval.callerUserId != null && (
                      <span>{t('settings.securityGuard.callerId')}: {String(approval.callerUserId)}</span>
                    )}
                    {approval.callerRole && (
                      <span>{t('settings.securityGuard.callerRole')}: {approval.callerRole}</span>
                    )}
                  </div>
                )}
                <div className="text-slate-400 leading-relaxed">{approval.reason}</div>
                <div className="rounded bg-black/20 px-2 py-1 font-mono text-[10px] text-slate-500 break-all">
                  {approval.paramsSummary}
                </div>
                <ApprovalParamsReview approval={approval} />
                <div className="flex flex-wrap items-center gap-2">
                  {approval.categories.map(category => (
                    <span key={category} className="rounded border border-white/10 px-1.5 py-0.5 text-[10px] text-slate-400">
                      {category}
                    </span>
                  ))}
                  <span className="text-[10px] text-slate-600">
                    {approval.attempts ?? 1} {t('settings.securityGuard.approvalAttempts')}
                  </span>
                  <span className="text-[10px] text-slate-700 font-mono">
                    {t('settings.securityGuard.fingerprint')} {approval.fingerprint.slice(0, 12)}
                  </span>
                  <span className="text-[10px] text-slate-600">{t('settings.securityGuard.exactApprovalHint')}</span>
                  {requiresOperatorProof && (
                    <Input
                      type="password"
                      value={operatorPasswords[approval.id] || ''}
                      placeholder={t('settings.securityGuard.operatorPasswordPrompt')}
                      containerClassName="w-56 shrink-0"
                      disabled={busy}
                      autoComplete="current-password"
                      onChange={event => setOperatorPasswords(current => ({
                        ...current,
                        [approval.id]: event.target.value,
                      }))}
                    />
                  )}
                  <div className="ml-auto flex gap-2">
                    <Button
                      size="xs"
                      variant="secondary"
                      disabled={busy || (requiresOperatorProof && !operatorPasswords[approval.id])}
                      onClick={() => void resolveApproval(approval, 'reject')}
                    >
                      {t('settings.securityGuard.reject')}
                    </Button>
                    <Button
                      size="xs"
                      variant="primary"
                      disabled={busy || (requiresOperatorProof && !operatorPasswords[approval.id])}
                      onClick={() => void resolveApproval(approval, 'approve')}
                    >
                      {t('settings.securityGuard.approve')}
                    </Button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
      <div className="space-y-2">
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-medium text-slate-400">{t('settings.securityGuard.recentEvents')}</span>
          <Button
            size="xs"
            variant="secondary"
            leftIcon={<RefreshCw className="w-3 h-3" />}
            onClick={() => void refreshGuardData()}
            disabled={busy}
          >
            {t('settings.securityGuard.refresh')}
          </Button>
        </div>
        {events.length === 0 ? (
          <div className="rounded-md border border-white/5 bg-black/10 px-3 py-2 text-xs text-slate-500">
            {t('settings.securityGuard.noEvents')}
          </div>
        ) : (
          <div className="max-h-52 overflow-y-auto rounded-md border border-white/5 bg-black/10 divide-y divide-white/5">
            {events.map(event => (
              <div key={event.id} className="px-3 py-2 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <span className={`font-medium ${event.severity === 'critical' ? 'text-red-300' : event.severity === 'high' ? 'text-amber-300' : 'text-slate-300'}`}>
                    {event.severity}
                  </span>
                  <span className="text-slate-300">{event.command}</span>
                  <span className="text-slate-500">{event.decision}</span>
                  <span className="ml-auto text-slate-600">{new Date(event.timestamp).toLocaleString()}</span>
                </div>
                <div className="mt-1 text-slate-500 leading-relaxed">{event.reason}</div>
                {event.categories.length > 0 && (
                  <div className="mt-1 flex flex-wrap gap-1">
                    {event.categories.map(category => (
                      <span key={category} className="rounded border border-white/10 px-1.5 py-0.5 text-[10px] text-slate-400">
                        {category}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

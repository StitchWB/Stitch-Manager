import { useEffect, useState } from 'react';
import { RefreshCw, ShieldCheck } from 'lucide-react';
import { toast } from 'sonner';
import { Button, Input, Select, Toggle } from '@/components/ui';
import { useEffectiveAdmin } from '@/hooks/useEffectiveAdmin';
import { SecurityGuardDeferredError } from '@/lib/backend/core/types';
import { listen, type UnlistenFn } from '@/lib/events';
import {
  approveSecurityGuardAction,
  getSecurityGuardStatus,
  listSecurityGuardEvents,
  listSecurityGuardPending,
  rejectSecurityGuardAction,
  setSecurityGuardOperatorPassword,
  updateSecurityGuardConfig,
  type SecurityGuardApproval,
  type SecurityGuardConfig,
  type SecurityGuardEvent,
  type SecurityGuardMode,
} from '@/lib/backend/modules/securityGuard';
import { t } from '@/lib/i18n';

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
  const [operatorPasswords, setOperatorPasswords] = useState<Record<string, string>>({});
  const [configOperatorPassword, setConfigOperatorPassword] = useState('');
  const [currentOperatorPassword, setCurrentOperatorPassword] = useState('');
  const [newOperatorPassword, setNewOperatorPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const isAdmin = useEffectiveAdmin();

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
    } catch (error) {
      if (error instanceof SecurityGuardDeferredError) {
        toast.warning(t('settings.securityGuard.actionDeferred'), {
          description: t('settings.securityGuard.actionDeferredDescription'),
        });
        await refreshGuardData();
      } else {
        toast.error(t('settings.securityGuard.saveFailed'), { description: String(error) });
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
        await approveSecurityGuardAction(approval.id, operatorPassword || undefined);
        setOperatorPasswords(current => ({ ...current, [approval.id]: '' }));
        toast.success(t('settings.securityGuard.actionApproved'), {
          description: t('settings.securityGuard.actionApprovedDescription', { command: approval.command }),
        });
      } else {
        await rejectSecurityGuardAction(approval.id, operatorPassword || undefined);
        setOperatorPasswords(current => ({ ...current, [approval.id]: '' }));
        toast.success(t('settings.securityGuard.actionRejected'));
      }
      await refreshGuardData();
    } catch (error) {
      toast.error(t('settings.securityGuard.approvalResolveFailed'), { description: String(error) });
    } finally {
      setBusy(false);
    }
  };

  const bootstrapOperatorPassword = async () => {
    if (!newOperatorPassword) return;
    if (operatorProofConfigured && !currentOperatorPassword) return;
    setBusy(true);
    try {
      await setSecurityGuardOperatorPassword(
        newOperatorPassword,
        operatorProofConfigured ? currentOperatorPassword : undefined,
      );
      setNewOperatorPassword('');
      setCurrentOperatorPassword('');
      toast.success(t('settings.securityGuard.operatorPasswordSaved'));
      await refreshGuardConfig();
    } catch (error) {
      toast.error(t('settings.securityGuard.operatorPasswordSaveFailed'), { description: String(error) });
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

  return (
    <div className="rounded-lg border border-white/10 bg-white/[0.02] p-4 space-y-4">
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
      {operatorProofSource !== 'dedicated' && (
        <div className="rounded-md border border-amber-500/20 bg-amber-500/[0.04] p-3 space-y-2">
          <div className="text-xs font-medium text-amber-200">
            {operatorProofSource === 'account'
              ? t('settings.securityGuard.operatorAccountProofTitle')
              : t('settings.securityGuard.operatorSetupTitle')}
          </div>
          <div className="text-xs text-slate-500 leading-relaxed">
            {operatorProofSource === 'account'
              ? t('settings.securityGuard.operatorAccountProofDescription')
              : t('settings.securityGuard.operatorSetupDescription')}
          </div>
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
            <Button
              size="xs"
              variant="secondary"
              disabled={busy || newOperatorPassword.length < 8 || (operatorProofConfigured && !currentOperatorPassword)}
              onClick={() => void bootstrapOperatorPassword()}
            >
              {t('settings.securityGuard.setOperatorPassword')}
            </Button>
          </div>
        </div>
      )}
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
                  <span className="ml-auto text-slate-600">{new Date(approval.createdAt).toLocaleString()}</span>
                </div>
                <div className="text-slate-400 leading-relaxed">{approval.reason}</div>
                <div className="rounded bg-black/20 px-2 py-1 font-mono text-[10px] text-slate-500 break-all">
                  {approval.paramsSummary}
                </div>
                {approval.paramsReview && (
                  <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-all rounded border border-white/10 bg-black/30 px-2 py-1 font-mono text-[10px] leading-relaxed text-slate-300">
                    {JSON.stringify(approval.paramsReview, null, 2)}
                  </pre>
                )}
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
                    <Button size="xs" variant="secondary" disabled={busy} onClick={() => void resolveApproval(approval, 'reject')}>
                      {t('settings.securityGuard.reject')}
                    </Button>
                    <Button size="xs" variant="primary" disabled={busy} onClick={() => void resolveApproval(approval, 'approve')}>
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

import { useCallback, useEffect, useMemo, useState } from 'react';
import { Play, RefreshCw, Square } from 'lucide-react';
import { toast } from 'sonner';

import {
  getOpenCodeGuardStatus,
  rotateOpenCodeGuard,
  startOpenCodeGuard,
  stopOpenCodeGuard,
  updateOpenCodeGuardConfig,
  type OpenCodeGuardConfig,
  type OpenCodeGuardState,
  type OpenCodeGuardStatus,
} from '@/lib/backend/modules/opencodeGuard';
import { Button, GlassCard, NumberInput, StatusBadge, Toggle } from '@/components/ui';
import { useEffectiveAdmin } from '@/hooks/useEffectiveAdmin';
import { t } from '@/lib/i18n';

const POLL_MS = 5000;

interface NumericField {
  key: keyof OpenCodeGuardConfig;
  label: string;
  min: number;
  max: number;
  step?: number;
  unit?: string;
}

const TIMING_FIELDS: NumericField[] = [
  { key: 'poll_seconds', label: 'opencode.guard.pollSeconds', min: 1, max: 300, step: 1 },
  { key: 'cooldown_seconds', label: 'opencode.guard.cooldownSeconds', min: 5, max: 3600, step: 5 },
  { key: 'hunt_gap_seconds', label: 'opencode.guard.huntGapSeconds', min: 1, max: 600, step: 1 },
  { key: 'rewall_seconds', label: 'opencode.guard.rewallSeconds', min: 10, max: 3600, step: 10 },
  { key: 'backoff_seconds', label: 'opencode.guard.backoffSeconds', min: 10, max: 3600, step: 10 },
  { key: 'proactive_age_seconds', label: 'opencode.guard.proactiveAge', min: 0, max: 86400, step: 60 },
];

const LIMIT_FIELDS: NumericField[] = [
  { key: 'max_draws', label: 'opencode.guard.maxDraws', min: 1, max: 50, step: 1, unit: '' },
  { key: 'failed_hops_max', label: 'opencode.guard.failedHopsMax', min: 1, max: 100, step: 1, unit: '' },
  { key: 'proactive_requests', label: 'opencode.guard.proactiveRequests', min: 0, max: 100000, step: 10, unit: '' },
  { key: 'port', label: 'opencode.guard.port', min: 0, max: 65535, step: 1, unit: '' },
];

const BOOL_FIELDS: Array<{ key: keyof OpenCodeGuardConfig; label: string }> = [
  { key: 'enabled', label: 'opencode.guard.enabled' },
  { key: 'watch', label: 'opencode.guard.watch' },
  { key: 'auto_resume', label: 'opencode.guard.autoResume' },
  { key: 'verify_ip', label: 'opencode.guard.verifyIp' },
  { key: 'wire_service', label: 'opencode.guard.wireService' },
];

function tr(key: string): string {
  return t(key);
}

const NUMERIC_KEYS = [...TIMING_FIELDS, ...LIMIT_FIELDS].map(f => f.key);

/** Server config + the user's still-unapplied numeric edits. */
function mergeNumericEdits(
  server: OpenCodeGuardConfig,
  local: OpenCodeGuardConfig | null
): OpenCodeGuardConfig {
  if (!local) return server;
  const merged: Record<string, unknown> = { ...server };
  for (const key of NUMERIC_KEYS) {
    if (local[key] !== server[key]) merged[key as string] = local[key];
  }
  return merged as OpenCodeGuardConfig;
}

function fmtTime(ts: string): string {
  const d = new Date(ts);
  return Number.isNaN(d.getTime()) ? ts : d.toLocaleTimeString();
}

export function GuardSection() {
  // All guard actions (config update, start, rotate) are admin_only backend
  // commands — the section is hidden entirely for non-admin sessions.
  const isAdmin = useEffectiveAdmin();
  const [state, setState] = useState<OpenCodeGuardState | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [draft, setDraft] = useState<OpenCodeGuardConfig | null>(null);

  const load = useCallback(async (silent = false) => {
    try {
      const next = await getOpenCodeGuardStatus();
      setState(next);
      setDraft(prev => mergeNumericEdits(next.config, prev));
    } catch (error) {
      if (!silent) toast.error(tr('opencode.guard.loadFailed'));
      console.error(error);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    const poll = window.setInterval(() => void load(true), POLL_MS);
    return () => {
      window.clearTimeout(timer);
      window.clearInterval(poll);
    };
  }, [load]);

  const guard: OpenCodeGuardStatus | null = state?.guard ?? null;
  const config: OpenCodeGuardConfig | null = draft ?? state?.config ?? null;

  const dirty = useMemo(() => {
    if (!state?.config || !draft) return false;
    return JSON.stringify(draft) !== JSON.stringify(state.config);
  }, [draft, state?.config]);

  const run = useCallback(
    async (name: string, fn: () => Promise<{ ok?: boolean; error?: string }>) => {
      setBusy(name);
      try {
        const res = await fn();
        if (res && res.ok === false) {
          toast.error(res.error || tr('opencode.guard.actionFailed'));
        } else {
          toast.success(tr('opencode.guard.actionDone'));
        }
        await load(true);
      } catch (error) {
        toast.error(tr('opencode.guard.actionFailed'));
        console.error(error);
      } finally {
        setBusy(null);
      }
    },
    [load]
  );

  const applyPatch = useCallback(
    (patch: Partial<OpenCodeGuardConfig>) => {
      void run('config', async () => {
        const res = await updateOpenCodeGuardConfig(patch);
        setDraft(prev => mergeNumericEdits(res.config, prev));
        return res;
      });
    },
    [run]
  );

  const applyDraft = useCallback(() => {
    if (!draft) return;
    void run('save', async () => {
      const res = await updateOpenCodeGuardConfig(draft);
      setDraft(res.config);
      return res;
    });
  }, [draft, run]);

  const stats = guard?.proxy_stats ?? {};

  if (!isAdmin) return null;

  return (
    <div className="space-y-6">
      <GlassCard className="p-6 space-y-4">
        <div className="flex items-start justify-between gap-4">
          <div>
            <h3 className="text-lg font-semibold mb-1">{tr('opencode.guard.title')}</h3>
            <p className="text-sm text-vsc-text-muted">{tr('opencode.guard.description')}</p>
          </div>
          <StatusBadge
            status={guard?.running ? 'active' : 'inactive'}
            size="sm"
            withDot
          >
            {guard?.running ? tr('opencode.guard.running') : tr('opencode.guard.stopped')}
          </StatusBadge>
        </div>

        {guard ? (
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-sm">
            <div>
              <div className="text-2xs uppercase text-slate-500 tracking-wider">
                {tr('opencode.guard.upstream')}
              </div>
              <div className="font-mono text-slate-200 truncate" title={guard.upstream}>
                {guard.upstream || '—'}
              </div>
            </div>
            <div>
              <div className="text-2xs uppercase text-slate-500 tracking-wider">
                {tr('opencode.guard.exitIp')}
              </div>
              <div className="font-mono text-slate-200">{guard.last_exit_ip || '—'}</div>
            </div>
            <div>
              <div className="text-2xs uppercase text-slate-500 tracking-wider">
                {tr('opencode.guard.tunnels')}
              </div>
              <div className="font-mono text-slate-200">
                {stats.tunnels ?? 0}
                <span className="text-slate-500"> / {stats.connections ?? 0}</span>
              </div>
            </div>
            <div>
              <div className="text-2xs uppercase text-slate-500 tracking-wider">
                {tr('opencode.guard.errors')}
              </div>
              <div className="font-mono text-slate-200">{stats.errors ?? 0}</div>
            </div>
          </div>
        ) : null}

        <div className="flex items-center gap-2 pt-1">
          {guard?.running ? (
            <Button
              variant="secondary"
              size="sm"
              disabled={busy !== null}
              isLoading={busy === 'stop'}
              onClick={() => void run('stop', stopOpenCodeGuard)}
              leftIcon={<Square size={14} />}
            >
              {tr('opencode.guard.stop')}
            </Button>
          ) : (
            <Button
              variant="primary"
              size="sm"
              disabled={busy !== null}
              isLoading={busy === 'start'}
              onClick={() => void run('start', () => startOpenCodeGuard())}
              leftIcon={<Play size={14} />}
            >
              {tr('opencode.guard.start')}
            </Button>
          )}
          <Button
            variant="secondary"
            size="sm"
            disabled={busy !== null || !guard?.proxy_running}
            isLoading={busy === 'rotate'}
            onClick={() => void run('rotate', () => rotateOpenCodeGuard())}
            leftIcon={<RefreshCw size={14} />}
          >
            {guard?.rotating ? tr('opencode.guard.rotating') : tr('opencode.guard.rotate')}
          </Button>
          {guard?.proxy_port ? (
            <span className="text-xs text-slate-500 font-mono">
              127.0.0.1:{guard.proxy_port}
            </span>
          ) : null}
        </div>
      </GlassCard>

      {config ? (
        <GlassCard className="p-6 space-y-5">
          <div>
            <h3 className="text-lg font-semibold mb-1">{tr('opencode.guard.settings')}</h3>
            <p className="text-sm text-vsc-text-muted">{tr('opencode.guard.settingsDesc')}</p>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
            {BOOL_FIELDS.map(field => (
              <Toggle
                key={field.key}
                size="sm"
                label={tr(field.label)}
                checked={Boolean(config[field.key])}
                disabled={busy !== null}
                onChange={value => {
                  const next = { ...config, [field.key]: value };
                  setDraft(next);
                  applyPatch({ [field.key]: value });
                }}
              />
            ))}
          </div>

          <div>
            <div className="text-2xs uppercase text-slate-500 tracking-wider mb-2">
              {tr('opencode.guard.timing')}
            </div>
            <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-3">
              {TIMING_FIELDS.map(field => (
                <NumberInput
                  key={field.key}
                  label={tr(field.label)}
                  min={field.min}
                  max={field.max}
                  step={field.step ?? 1}
                  unit={field.unit ?? tr('common.secondsUnit')}
                  value={Number(config[field.key] ?? field.min)}
                  disabled={busy !== null}
                  onChange={value =>
                    setDraft(prev => (prev ? { ...prev, [field.key]: value } : prev))
                  }
                />
              ))}
            </div>
          </div>

          <div>
            <div className="text-2xs uppercase text-slate-500 tracking-wider mb-2">
              {tr('opencode.guard.limits')}
            </div>
            <div className="grid grid-cols-2 md:grid-cols-3 gap-3">
              {LIMIT_FIELDS.map(field => (
                <NumberInput
                  key={field.key}
                  label={tr(field.label)}
                  min={field.min}
                  max={field.max}
                  step={field.step ?? 1}
                  unit={field.unit ?? ''}
                  value={Number(config[field.key] ?? field.min)}
                  disabled={busy !== null}
                  onChange={value =>
                    setDraft(prev => (prev ? { ...prev, [field.key]: value } : prev))
                  }
                />
              ))}
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Button
              variant="primary"
              size="sm"
              disabled={busy !== null || !dirty}
              isLoading={busy === 'save'}
              onClick={applyDraft}
            >
              {tr('opencode.guard.apply')}
            </Button>
            {dirty ? (
              <span className="text-xs text-amber-400/80">{tr('opencode.guard.unsaved')}</span>
            ) : null}
          </div>
        </GlassCard>
      ) : null}

      <GlassCard className="p-6 space-y-3">
        <h3 className="text-lg font-semibold">{tr('opencode.guard.events')}</h3>
        {guard && guard.events.length > 0 ? (
          <div className="space-y-1 font-mono text-xs">
            {guard.events.map((ev, i) => (
              <div key={`${ev.ts}-${i}`} className="flex gap-3 text-slate-400">
                <span className="text-slate-600 shrink-0">{fmtTime(ev.ts)}</span>
                <span
                  className={
                    ev.kind === 'error' || ev.kind === 'backoff' || ev.kind === 'resume-fail'
                      ? 'text-red-400/90'
                      : ev.kind === 'hop'
                        ? 'text-emerald-400/90'
                        : 'text-slate-300'
                  }
                >
                  [{ev.kind}] {ev.message}
                </span>
              </div>
            ))}
          </div>
        ) : (
          <p className="text-sm text-vsc-text-muted">{tr('opencode.guard.noEvents')}</p>
        )}
      </GlassCard>

      {loading && !state ? (
        <p className="text-sm text-slate-500">{tr('opencode.guard.loading')}</p>
      ) : null}
    </div>
  );
}

import { useEffect, useState } from 'react';
import { RefreshCw, ShieldCheck } from 'lucide-react';
import { toast } from 'sonner';
import { Toggle } from '@/components/ui';
import { useEffectiveAdmin } from '@/hooks/useEffectiveAdmin';
import {
  getSecurityGuardStatus,
  listSecurityGuardEvents,
  updateSecurityGuardConfig,
  type SecurityGuardConfig,
  type SecurityGuardEvent,
  type SecurityGuardMode,
} from '@/lib/backend/modules/securityGuard';

export function SecurityGuardSection() {
  const [mode, setMode] = useState<SecurityGuardMode>('monitor');
  const [notifyUi, setNotifyUi] = useState(true);
  const [notifyLog, setNotifyLog] = useState(true);
  const [minSeverity, setMinSeverity] = useState<SecurityGuardConfig['minSeverity']>('medium');
  const [events, setEvents] = useState<SecurityGuardEvent[]>([]);
  const [busy, setBusy] = useState(false);
  const isAdmin = useEffectiveAdmin();

  useEffect(() => {
    let cancelled = false;
    void getSecurityGuardStatus().then(cfg => {
      if (cancelled) return;
      setMode(cfg.mode);
      setNotifyUi(cfg.notifyUi);
      setNotifyLog(cfg.notifyLog);
      setMinSeverity(cfg.minSeverity);
    }).catch(error => {
      console.error('Failed to load security guard config:', error);
    });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    void refreshEvents();
  }, []);

  const refreshEvents = async () => {
    try {
      setEvents(await listSecurityGuardEvents(12));
    } catch (error) {
      console.error('Failed to load security guard events:', error);
    }
  };

  const save = async (patch: Parameters<typeof updateSecurityGuardConfig>[0]) => {
    if (!isAdmin) return;
    setBusy(true);
    try {
      const cfg = await updateSecurityGuardConfig(patch);
      setMode(cfg.mode);
      setNotifyUi(cfg.notifyUi);
      setNotifyLog(cfg.notifyLog);
      setMinSeverity(cfg.minSeverity);
    } catch (error) {
      toast.error('Failed to save security guard settings', { description: String(error) });
    } finally {
      setBusy(false);
    }
  };

  if (!isAdmin) return null;

  return (
    <div className="rounded-lg border border-white/10 bg-white/[0.02] p-4 space-y-4">
      <div className="flex items-center gap-3">
        <div className="w-9 h-9 rounded-lg bg-emerald-500/15 border border-emerald-500/30 flex items-center justify-center shrink-0">
          <ShieldCheck className="w-4 h-4 text-emerald-300" />
        </div>
        <div>
          <h4 className="text-sm font-medium text-slate-200">Security guard</h4>
          <p className="text-xs text-slate-500 leading-relaxed">
            Monitor risky agent/plugin actions without interrupting normal work. Alarm blocks only critical trust-boundary violations.
          </p>
        </div>
      </div>
      <div className="grid gap-3 md:grid-cols-3 md:items-center">
        <label className="text-xs text-slate-400">
          Mode
          <select
            className="mt-1 w-full rounded-md border border-white/10 bg-slate-900 px-2 py-1.5 text-sm text-slate-200"
            value={mode}
            disabled={busy}
            onChange={event => {
              const next = event.target.value as SecurityGuardMode;
              setMode(next);
              void save({ mode: next });
            }}
          >
            <option value="off">Off</option>
            <option value="monitor">Monitoring</option>
            <option value="alarm">Alarm</option>
          </select>
        </label>
        <Toggle
          label="UI notifications"
          checked={notifyUi}
          disabled={busy}
          onChange={value => {
            setNotifyUi(value);
            void save({ notifyUi: value });
          }}
        />
        <Toggle
          label="Log notifications"
          checked={notifyLog}
          disabled={busy}
          onChange={value => {
            setNotifyLog(value);
            void save({ notifyLog: value });
          }}
        />
      </div>
      <label className="block text-xs text-slate-400 max-w-56">
        Recorded severity
        <select
          className="mt-1 w-full rounded-md border border-white/10 bg-slate-900 px-2 py-1.5 text-sm text-slate-200"
          value={minSeverity}
          disabled={busy}
          onChange={event => {
            const next = event.target.value as SecurityGuardConfig['minSeverity'];
            setMinSeverity(next);
            void save({ minSeverity: next });
          }}
        >
          <option value="low">Low and above</option>
          <option value="medium">Medium and above</option>
          <option value="high">High and above</option>
          <option value="critical">Critical only</option>
        </select>
      </label>
      <div className="space-y-2">
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-medium text-slate-400">Recent events</span>
          <button
            type="button"
            className="inline-flex items-center gap-1 rounded-md border border-white/10 px-2 py-1 text-xs text-slate-300 hover:bg-white/5 disabled:opacity-50"
            onClick={() => void refreshEvents()}
            disabled={busy}
          >
            <RefreshCw className="w-3 h-3" />
            Refresh
          </button>
        </div>
        {events.length === 0 ? (
          <div className="rounded-md border border-white/5 bg-black/10 px-3 py-2 text-xs text-slate-500">
            No guard events recorded.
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

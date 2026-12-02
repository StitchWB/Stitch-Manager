import { useCallback, useEffect, useState } from 'react';
import { RefreshCw, ShieldCheck, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import { Button, LoadingSpinner } from '@/components/ui';
import {
  listSessions,
  revokeOtherSessions,
  revokeSession,
  type AuthSession,
} from '@/lib/backend/modules/auth';
import { t } from '@/lib/i18n';
import { formatDateTime } from '@/lib/utils';

function compactUserAgent(userAgent: string | null): string {
  if (!userAgent) return t('settings.sessions.unknownDevice');
  return userAgent.length > 90 ? `${userAgent.slice(0, 90)}…` : userAgent;
}

/**
 * Current-user session inventory and self-service revocation.
 *
 * Admin inventory is exposed by the backend per-user endpoint; this settings
 * surface intentionally stays ownership-scoped because it is available to
 * every authenticated user, not just admins.
 */
export function SessionSecuritySection() {
  const [sessions, setSessions] = useState<AuthSession[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [revokingOthers, setRevokingOthers] = useState(false);

  const load = useCallback(async (showSpinner = false) => {
    if (showSpinner) setRefreshing(true);
    try {
      const rows = await listSessions();
      setSessions(rows);
    } catch (error) {
      toast.error(error instanceof Error && error.message ? error.message : t('settings.sessions.loadFailed'));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    queueMicrotask(() => {
      void load();
    });
  }, [load]);

  const handleRevoke = async (id: number) => {
    setBusyId(id);
    try {
      await revokeSession(id);
      toast.success(t('settings.sessions.revoked'));
      await load();
    } catch (error) {
      toast.error(error instanceof Error && error.message ? error.message : t('settings.sessions.revokeFailed'));
    } finally {
      setBusyId(null);
    }
  };

  const handleRevokeOthers = async () => {
    setRevokingOthers(true);
    try {
      const revoked = await revokeOtherSessions();
      toast.success(t('settings.sessions.revokedOthers', { count: revoked }));
      await load();
    } catch (error) {
      toast.error(error instanceof Error && error.message ? error.message : t('settings.sessions.revokeFailed'));
    } finally {
      setRevokingOthers(false);
    }
  };

  const otherCount = sessions.filter(session => !session.current).length;

  return (
    <section className="rounded-lg border border-white/10 bg-white/[0.02] p-4" data-testid="session-security-section">
      <div className="flex items-start justify-between gap-3 mb-4">
        <div className="flex items-center gap-3 min-w-0">
          <div className="w-9 h-9 rounded-lg bg-emerald-500/15 border border-emerald-500/30 flex items-center justify-center shrink-0">
            <ShieldCheck className="w-4 h-4 text-emerald-300" />
          </div>
          <div className="min-w-0">
            <h4 className="text-sm font-medium text-slate-200">
              {t('settings.sessions.title')}
            </h4>
            <p className="text-xs text-slate-500 leading-relaxed">
              {t('settings.sessions.description')}
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <Button
            variant="ghost"
            size="sm"
            onClick={() => void load(true)}
            isLoading={refreshing}
            leftIcon={<RefreshCw className="w-3.5 h-3.5" />}
          >
            {t('settings.sessions.refresh')}
          </Button>
          {otherCount > 0 && (
            <Button
              variant="danger"
              size="sm"
              onClick={() => void handleRevokeOthers()}
              isLoading={revokingOthers}
            >
              {t('settings.sessions.revokeOthers')}
            </Button>
          )}
        </div>
      </div>

      {loading ? (
        <div className="flex items-center justify-center py-6 text-slate-500">
          <LoadingSpinner size="sm" />
        </div>
      ) : sessions.length === 0 ? (
        <div className="py-4 text-sm text-slate-500">{t('settings.sessions.empty')}</div>
      ) : (
        <div className="space-y-2">
          {sessions.map(session => (
            <div
              key={session.id}
              className="rounded-lg border border-white/10 bg-black/10 px-3 py-2 flex items-center justify-between gap-3"
              data-testid={`session-row-${session.id}`}
            >
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="text-sm text-slate-200 truncate" title={session.user_agent ?? undefined}>
                    {compactUserAgent(session.user_agent)}
                  </span>
                  {session.current && (
                    <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[10px] uppercase tracking-wide text-emerald-300">
                      {t('settings.sessions.current')}
                    </span>
                  )}
                </div>
                <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-slate-500">
                  <span>{t('settings.sessions.ip')}: {session.ip_address || '—'}</span>
                  <span>{t('settings.sessions.lastSeen')}: {formatDateTime(session.last_seen_at)}</span>
                  <span>{t('settings.sessions.expires')}: {formatDateTime(session.expires_at)}</span>
                  <span>{t('settings.sessions.absoluteExpires')}: {formatDateTime(session.absolute_expires_at)}</span>
                </div>
              </div>
              {!session.current && (
                <Button
                  variant="danger"
                  size="xs"
                  onClick={() => void handleRevoke(session.id)}
                  isLoading={busyId === session.id}
                  leftIcon={<Trash2 className="w-3 h-3" />}
                >
                  {t('settings.sessions.revoke')}
                </Button>
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

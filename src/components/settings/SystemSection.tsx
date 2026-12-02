import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Lock, Store } from 'lucide-react';
import { toast } from 'sonner';
import { Toggle } from '@/components/ui';
import { getDatabasePath } from '@/lib/backend';
import { getSettings } from '@/lib/backend'; // permission-gate: get_settings requires section.settings — only mounted under /settings (<SectionRoute section="section.settings">)
import { t } from '@/lib/i18n';
import { useAuthStore, effectiveRole } from '@/stores/auth';
import { useCopyToClipboard } from '@/hooks/useCopyToClipboard';
import type { SettingsData } from '@/types/generated';
import { IDEPathsSection } from './IDEPathsSection';
import { DatabaseSection } from './DatabaseSection';
import { TelemetrySection } from './TelemetrySection';
import { SecurityGuardSection } from './SecurityGuardSection';
import { SessionSecuritySection } from './SessionSecuritySection';
import { saveSettingsSlice, useDebouncedSave } from './shared';
import { useOperatorPasswordPrompt } from '@/components/auth/useOperatorPasswordPrompt';
import { asSecurityGuardDeferredError } from '@/lib/securityGuard/deferred';

export function SystemSection() {
  const { copy } = useCopyToClipboard();
  const operatorPrompt = useOperatorPasswordPrompt();

  const authEnabled = useAuthStore(state => state.enabled);
  const authUser = useAuthStore(state => state.user);
  const enforceLogin = useAuthStore(state => state.enforceLogin);
  const setLoginPolicy = useAuthStore(state => state.setLoginPolicy);
  const [enforceLoginDraft, setEnforceLoginDraft] = useState(enforceLogin);
  const [policyBusy, setPolicyBusy] = useState(false);
  // Adjust the draft during render (not in an effect) to avoid cascading renders (react-hooks/set-state-in-effect).
  const [prevEnforceLogin, setPrevEnforceLogin] = useState(enforceLogin);
  if (enforceLogin !== prevEnforceLogin) {
    setPrevEnforceLogin(enforceLogin);
    setEnforceLoginDraft(enforceLogin);
  }

  const [customIdePaths, setCustomIdePaths] = useState<Record<string, string>>({});
  const [dbPath, setDbPath] = useState<string>('');
  // get_database_path is admin_only — skip the fetch (and the guaranteed
  // 403) for non-admin sessions; the field stays on its fallback.
  const isAdmin = !authEnabled || effectiveRole(authUser) === 'admin';

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const data = (await getSettings()) as unknown as SettingsData;
        if (!cancelled) setCustomIdePaths(data.customIdePaths || {});
      } catch (error) {
        console.error('Failed to load settings:', error);
        toast.error(t('settings.loadFailed'), { description: String(error) });
      }
      if (!isAdmin) return;
      try {
        const path = await getDatabasePath();
        if (!cancelled) setDbPath(path);
      } catch (e) {
        console.error('Failed to get database path:', e);
        if (!cancelled) setDbPath('./stitch.db'); // Fallback
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [isAdmin]);

  const saveIdePaths = useCallback(async () => {
    await saveSettingsSlice({ customIdePaths }, 'Failed to save settings');
  }, [customIdePaths]);
  const debouncedSave = useDebouncedSave(saveIdePaths);

  return (
    <>
      <IDEPathsSection
        customIdePaths={customIdePaths}
        onCustomIdePathsChange={paths => {
          setCustomIdePaths(paths);
          debouncedSave();
        }}
      />
      <DatabaseSection dbPath={dbPath} onCopy={copy} />
      <TelemetrySection />
      <SecurityGuardSection />
      {authEnabled && authUser && <SessionSecuritySection />}
      <div className="rounded-lg border border-white/10 bg-white/[0.02] p-4 flex items-center justify-between gap-3">
        <div className="flex items-center gap-3 min-w-0">
          <div className="w-9 h-9 rounded-lg bg-indigo-500/15 border border-indigo-500/30 flex items-center justify-center shrink-0">
            <Store className="w-4 h-4 text-indigo-300" />
          </div>
          <div className="min-w-0">
            <h4 className="text-sm font-medium text-slate-200">
              {t('marketplace.title')}
            </h4>
            <p className="text-xs text-slate-500">
              {t('marketplace.subtitle')}
            </p>
          </div>
        </div>
        <Link
          to="/marketplace"
          className="text-xs font-medium text-indigo-300 hover:text-indigo-200 transition-colors shrink-0"
        >
          {t('marketplace.title')} →
        </Link>
      </div>
      {/* Admin previewing a non-admin role loses this toggle until the preview exits. */}
      {authEnabled && effectiveRole(authUser) === 'admin' && (
        <div
          className="rounded-lg border border-white/10 bg-white/[0.02] p-4 flex items-center justify-between gap-3"
          data-testid="auth-policy-toggle-row"
        >
          <div className="flex items-center gap-3 min-w-0">
            <div className="w-9 h-9 rounded-lg bg-indigo-500/15 border border-indigo-500/30 flex items-center justify-center shrink-0">
              <Lock className="w-4 h-4 text-indigo-300" />
            </div>
            <div className="min-w-0">
              <h4 className="text-sm font-medium text-slate-200">
                {t('settings.authPolicy.title')}
              </h4>
              <p className="text-xs text-slate-500 leading-relaxed">
                {t('settings.authPolicy.description')}
              </p>
            </div>
          </div>
          <Toggle
            label=""
            checked={enforceLoginDraft}
            disabled={policyBusy}
            onChange={async v => {
              const prev = enforceLoginDraft;
              setEnforceLoginDraft(v);
              setPolicyBusy(true);
              try {
                const operatorPassword = await operatorPrompt.requestPassword({
                  description: t('settings.authPolicy.title'),
                }) ?? undefined;
                if (!operatorPassword) {
                  setEnforceLoginDraft(prev);
                  return;
                }
                await setLoginPolicy(v, operatorPassword);
                toast.success(t('settings.authPolicy.updated'));
              } catch (error) {
                // Revert the toggle on error. A 423 already produced the
                // canonical approval/manual-retry toast in the endpoint wrapper.
                setEnforceLoginDraft(prev);
                if (!asSecurityGuardDeferredError(error)) {
                  toast.error(error instanceof Error && error.message ? error.message : t('settings.authPolicy.updateFailed'));
                }
              } finally {
                setPolicyBusy(false);
              }
            }}
          />
        </div>
      )}
      {operatorPrompt.promptModal}
    </>
  );
}

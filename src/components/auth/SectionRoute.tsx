/**
 * SectionRoute — route guard for permission-gated sections. Wraps pages
 * whose Sidebar entry is hidden behind a ``section.*`` permission key so
 * a logged-in user without the key gets a clean "no access" state instead
 * of a half-broken page (Sidebar already hides the link; this covers
 * direct navigation and the command palette).
 *
 * Mirrors AdminRoute: when auth is disabled the gate in App.tsx never
 * renders the routes at all, and hasPermission() fails open — so this
 * guard only bites when auth is enabled and the key is missing.
 */

import { useNavigate, Navigate } from 'react-router-dom';
import type { ReactNode } from 'react';
import { Home, ShieldAlert } from 'lucide-react';
import { useAuthStore } from '../../stores/auth';
import { Button } from '@/components/ui';
import { t } from '@/lib/i18n';

interface SectionRouteProps {
  /** Full permission key, e.g. "section.settings". */
  section: string;
  children: ReactNode;
}

export function SectionRoute({ section, children }: SectionRouteProps) {
  const navigate = useNavigate();
  const user = useAuthStore(state => state.user);
  const hasPermission = useAuthStore(state => state.hasPermission);

  if (!user) {
    // No session — the gate in App.tsx should have caught this, but guard
    // against direct navigation just in case.
    return <Navigate to="/app" replace />;
  }

  if (!hasPermission(section)) {
    return (
      <div className="flex flex-col items-center justify-center h-full">
        <div className="text-center">
          <div className="flex justify-center mb-6">
            <div className="w-16 h-16 rounded-full bg-amber-500/10 flex items-center justify-center">
              <ShieldAlert className="w-8 h-8 text-amber-400" />
            </div>
          </div>
          <h1 className="text-4xl font-bold text-white mb-2">{t('permissions.noAccessTitle')}</h1>
          <p className="text-slate-400 mb-6">{t('permissions.noAccessDescription')}</p>
          <Button
            onClick={() => navigate('/app')}
            variant="primary"
            size="md"
            leftIcon={<Home className="w-4 h-4" />}
            className="mx-auto"
          >
            {t('notFoundPage.goHome')}
          </Button>
        </div>
      </div>
    );
  }

  return <>{children}</>;
}

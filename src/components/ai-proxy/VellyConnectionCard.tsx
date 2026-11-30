import { useEffect, useState } from 'react';
import { Server } from 'lucide-react';
import { Link } from 'react-router-dom';
import { toast } from 'sonner';
import { Button, EmptyState, GlassCard, Input } from '@/components/ui';
import { API_BASE_URL } from '@/lib/backend/core/invoke';
import { isDesktopApp } from '@/lib/backend/core/url';
import { getAvailableModelsSafe, getLocalChatToken } from '@/lib/backend/modules/aiProxy';
import { useAppStore } from '@/stores/app';
import { useEffectiveAdmin } from '@/hooks/useEffectiveAdmin';
import { t } from '@/lib/i18n';

export function VellyConnectionCard() {
  // Subscribing to language keeps t() output in sync on locale switch.
  useAppStore(state => state.language);
  // get_local_chat_token is admin_only — hide the key-copy button for
  // non-admin sessions instead of serving a guaranteed 403.
  const isAdmin = useEffectiveAdmin();
  const [count, setCount] = useState(0);
  const [copying, setCopying] = useState(false);
  const desktop = isDesktopApp();
  const baseUrl = new URL(`${API_BASE_URL}/v1`, window.location.origin).href;

  useEffect(() => {
    if (!desktop) return;
    let disposed = false;
    let loading = false;
    const refresh = async () => {
      if (loading) return;
      loading = true;
      try {
        const rows = await getAvailableModelsSafe();
        if (!disposed) setCount(rows.filter(row => row.provider === 'velly').length);
      } catch {
        if (!disposed) setCount(0);
      } finally {
        loading = false;
      }
    };
    void refresh();
    const timer = window.setInterval(() => { void refresh(); }, 10000);
    window.addEventListener('focus', refresh);
    return () => {
      disposed = true;
      window.clearInterval(timer);
      window.removeEventListener('focus', refresh);
    };
  }, [desktop]);

  const copy = async (key: boolean) => {
    setCopying(true);
    try {
      await navigator.clipboard.writeText(key ? await getLocalChatToken() : baseUrl);
      toast.success(t('velly.copied'));
    } catch {
      toast.error(t('velly.copyGatewayFailed'));
    } finally {
      setCopying(false);
    }
  };

  if (!desktop) return null;

  if (!count) {
    return (
      <GlassCard className="w-full max-w-[1600px] p-4">
        <EmptyState
          icon={Server}
          title={t('velly.noModelsTitle')}
          description={t('velly.noModelsDescription')}
        />
      </GlassCard>
    );
  }

  return (
    <GlassCard className="w-full max-w-[1600px] space-y-3 p-4">
      <h2 className="text-sm font-semibold text-white">{t('velly.cardTitle')}</h2>
      <p className="text-xs text-slate-400">
        {t('velly.cardDescription', { count })}
      </p>
      <Input label="Velly Gateway URL" value={baseUrl} readOnly className="font-mono text-xs" />
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="secondary" disabled={copying} onClick={() => { void copy(false); }}>
          {t('velly.copyGatewayUrl')}
        </Button>
        {isAdmin && (
          <Button size="sm" variant="secondary" disabled={copying} onClick={() => { void copy(true); }}>
            {t('velly.copyGatewayKey')}
          </Button>
        )}
        <Link to="/ai/routing?tab=models" className="text-xs text-indigo-300">
          {t('velly.modelsAndRoutes')}
        </Link>
      </div>
    </GlassCard>
  );
}

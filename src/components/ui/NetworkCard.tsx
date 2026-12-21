import { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  AlertCircle,
  CheckCircle2,
  ExternalLink,
} from 'lucide-react';

import { parseProxyString, validateProxyString } from '../../lib/proxyUtils';
import { t } from '@/lib/i18n';
import { Button } from './Button';
import { Input } from './Input';
import { SegmentedControl } from './SegmentedControl';
import { Select } from './Select';
import { useUIPreferencesStore } from '../../stores/uiPreferences';

export interface NetworkConfig {
  enabled: boolean;
  url: string;
  username?: string;
  password?: string;
  type: 'http' | 'socks5';
  list: string;
  rotationEnabled: boolean;
  ipPolicy?: 'per_run' | 'per_account' | 'on_failure' | 'every_n';
  ipReuseCount?: number;
}

interface NetworkCardProps {
  config: NetworkConfig;
  onChange: (config: Partial<NetworkConfig>) => void;
  disabled?: boolean;
}

const CONNECTION_MODE_OPTIONS = [
  { labelKey: 'network.connectionDirect', value: 'direct' },
  { labelKey: 'network.connectionProxy', value: 'proxy' },
];

const PROXY_TYPE_OPTIONS = [
  { label: 'HTTP', value: 'http' },
  { label: 'SOCKS5', value: 'socks5' },
];

const IP_POLICY_OPTIONS = [
  { labelKey: 'network.ipPolicyPerRun', value: 'per_run' },
  { labelKey: 'network.ipPolicyPerAccount', value: 'per_account' },
  { labelKey: 'network.ipPolicyOnFailure', value: 'on_failure' },
  { labelKey: 'network.ipPolicyEveryN', value: 'every_n' },
];

export function NetworkCard({ config, onChange, disabled }: NetworkCardProps) {
  const navigate = useNavigate();
  const [validationError, setValidationError] = useState<string | null>(null);

  const parsedProxy = useMemo(() => {
    if (!config.enabled || !config.url || config.url.includes('\n')) return null;
    return parseProxyString(config.url, config.type);
  }, [config.enabled, config.url, config.type]);

  const connectionMode = config.enabled ? 'proxy' : 'direct';

  const handleModeChange = (mode: string) => {
    onChange({ enabled: mode === 'proxy' });
    if (mode === 'direct') setValidationError(null);
  };

  const handleSingleProxyChange = (value: string) => {
    onChange({ url: value });
    if (!value.trim()) {
      setValidationError(null);
      return;
    }
    setValidationError(validateProxyString(value));
  };

  const openProxyLibrary = () => {
    // Programmatically select the connectivity tab in Settings before navigating
    useUIPreferencesStore.getState().setComponentPreference('settings-active-category', 'connectivity');
    navigate('/settings');
  };

  // Summary of the rotation proxy list (stored as a multiline string in
  // config.list; config.url is the single-proxy field and stays empty in
  // rotation mode).
  const listSummary = useMemo(() => {
    if (!config.list) return null;
    const lines = config.list.split('\n').filter(l => l.trim());
    if (lines.length === 0) return null;
    const enabled = lines.filter(l => !l.startsWith('0|')).length;
    return t('network.listSummary', { enabled, total: lines.length });
  }, [config.list]);

  return (
    <div className="flex flex-col gap-1.5">
      {/* ── Connection mode + proxy type in one row ── */}
      <div className="flex gap-2">
        <div className="flex-1">
          <SegmentedControl
            options={CONNECTION_MODE_OPTIONS.map(o => ({ value: o.value, label: t(o.labelKey) }))}
            value={connectionMode}
            onChange={handleModeChange}
            disabled={disabled}
            size="sm"
          />
        </div>
        {config.enabled && (
          <div className="flex-1">
            <SegmentedControl
              options={PROXY_TYPE_OPTIONS}
              value={config.type}
              onChange={(v) => onChange({ type: v as 'http' | 'socks5' })}
              size="sm"
              disabled={disabled}
            />
          </div>
        )}
      </div>

      {/* ── Proxy settings (only when proxy mode) ── */}
      {config.enabled && (
        <>
          {/* Proxy input — always single proxy here; library is in Settings */}
          <div className="flex flex-col gap-1.5">
            <Input
              type="text"
              label={config.rotationEnabled && listSummary ? t('network.proxyFromLibrary', { summary: listSummary }) : t('network.proxyUrlLabel')}
              value={config.rotationEnabled ? '' : config.url}
              onChange={(e) => handleSingleProxyChange(e.target.value)}
              onBlur={(e) => setValidationError(validateProxyString(e.target.value) ?? null)}
              placeholder="138.249.63.52:63942:user:pass"
              hint={config.rotationEnabled ? t('network.rotationUsesLibraryHint') : undefined}
              error={validationError ?? undefined}
              disabled={disabled || config.rotationEnabled}
            />

            {config.rotationEnabled && listSummary && (
              <div className="flex items-center gap-2 text-xs text-slate-400 bg-slate-800/30 rounded px-2.5 py-2">
                <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                <span>{listSummary} — {t('uiTexts.networkManage')}</span>
              </div>
            )}

            {parsedProxy && !validationError && !config.rotationEnabled && (
              <div className="flex items-center gap-2 text-xs text-emerald-400 bg-emerald-500/10 border border-emerald-500/20 rounded px-2.5 py-1.5">
                <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
                <span className="font-mono">{parsedProxy.host}:{parsedProxy.port}</span>
                {parsedProxy.username && (
                  <span className="text-emerald-500/70">· {parsedProxy.username}</span>
                )}
                <span className="ml-auto uppercase text-emerald-500/60">{parsedProxy.type}</span>
              </div>
            )}

            {validationError && (
              <div className="flex items-start gap-2 text-xs text-red-400 bg-red-500/10 border border-red-500/20 rounded px-2.5 py-1.5">
                <AlertCircle className="w-3.5 h-3.5 mt-0.5 shrink-0" />
                <span>{validationError}</span>
              </div>
            )}
          </div>

          {/* Library link */}
          <Button
            variant="ghost"
            size="xs"
            onClick={openProxyLibrary}
            disabled={disabled}
            rightIcon={<ExternalLink className="w-3 h-3" />}
            className="w-full justify-between text-slate-500 hover:text-slate-300 border border-white/[0.06] hover:border-white/[0.12] rounded-md px-2 py-1 text-[10px]"
          >
            {t('uiTexts.proxyLibraryTitle')}
          </Button>

          {config.rotationEnabled && (
            <div className="flex flex-col gap-1.5">
              <Select
                label={t('network.ipPolicyLabel')}
                options={IP_POLICY_OPTIONS.map(o => ({ value: o.value, label: t(o.labelKey) }))}
                value={config.ipPolicy ?? 'per_run'}
                onValueChange={(v) => onChange({ ipPolicy: v as NetworkConfig['ipPolicy'] })}
                disabled={disabled}
              />
              {(config.ipPolicy ?? 'per_run') === 'every_n' && (
                <Input
                  type="number"
                  min={1}
                  label={t('network.ipReuseEveryN')}
                  value={config.ipReuseCount ?? 1}
                  onChange={(e) =>
                    onChange({ ipReuseCount: Math.max(1, Number(e.target.value) || 1) })
                  }
                  disabled={disabled}
                />
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}

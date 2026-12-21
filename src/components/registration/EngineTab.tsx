import { t } from "@/lib/i18n";
import { useState, useEffect } from 'react';
import {
  Settings2,
  ChevronDown,
  ChevronUp,
  AlertTriangle,
} from
  'lucide-react';
import { safeInvoke } from '../../lib/backend/core';
import { cn } from '../../lib/utils';
import { useRuntimeStore } from '@/stores/registration/runtime.store';
import { Tooltip } from '@/components/ui/Tooltip';
import type { ProviderName } from '../../types/ui';
import type { LogVerbosity } from '../../constants/logging';
import { LOG_VERBOSITY_OPTIONS } from '../../constants/logging';
import { GlassCard, Select, Toggle, Textarea, Badge } from '@/components/ui';
import { NumberInput } from '../ui/NumberInput';
import type { BrowserEngineId } from '@/lib/browser/engines';
import { ButtonBase } from '@/components/ui/ButtonBase';

export type { BrowserEngineId };

interface EngineInfo {
  id: string;
  displayName: string;
  available: boolean;
  supportedProviders?: string[];
  engineInstalled?: boolean;
  engineVersion?: string | null;
  fingerprints?: number;
  updating?: boolean;
  updateError?: string | null;
}

interface BrowserSectionProps {
  provider: ProviderName;
  browserEngine: string;
  onBrowserEngineChange: (engine: string) => void;
  headless: boolean;
  onHeadlessChange: (enabled: boolean) => void;
  realisticTyping: boolean;
  onRealisticTypingChange: (enabled: boolean) => void;
  humanDelays: boolean;
  onHumanDelaysChange: (enabled: boolean) => void;
  screenshotsOnError: boolean;
  onScreenshotsOnErrorChange: (enabled: boolean) => void;
  disabled?: boolean;
}

// Compact collapsible group — minimal chrome, persists to localStorage
function CompactGroup({
  title,
  children,
  defaultExpanded = false




}: { title: string; children: React.ReactNode; defaultExpanded?: boolean; }) {
  const storageKey = `engine-tab-expanded-${title}`;
  const [expanded, setExpanded] = useState(() => {
    try {
      const stored = localStorage.getItem(storageKey);
      return stored !== null ? stored === 'true' : defaultExpanded;
    } catch {
      return defaultExpanded;
    }
  });
  const toggle = () => {
    const next = !expanded;
    setExpanded(next);
    try {
      localStorage.setItem(storageKey, String(next));
    } catch {

      // ignore
    }
  };
  return (
    <div className="border-t border-white/[0.06] first:border-0">
      <div
        onClick={toggle}
        className="w-full flex items-center justify-between py-1.5 group cursor-pointer"
        role="button"
        tabIndex={0}
        onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(); } }}
      >

        <span className="text-[10px] font-semibold text-slate-600 tracking-wide group-hover:text-slate-500 transition-colors">
          {title}
        </span>
        {expanded ?
          <ChevronUp className="w-3 h-3 text-slate-700 group-hover:text-slate-500" /> :
          <ChevronDown className="w-3 h-3 text-slate-700 group-hover:text-slate-500" />
        }
      </div>
      <div
        className={cn(
          'overflow-hidden transition-all duration-200',
          expanded ? 'max-h-[800px] opacity-100 pb-2' : 'max-h-0 opacity-0'
        )}>

        {children}
      </div>
    </div>);

}

// Inline toggle — label + toggle close together
function InlineToggle({
  label,
  tooltip,
  checked,
  onChange,
  disabled






}: { label: string; tooltip?: string; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean; }) {
  const content =
    <div className="flex items-center gap-2">
      <span className="text-xs text-slate-400">{label}</span>
      <Toggle
        label=""
        checked={checked}
        onChange={onChange}
        disabled={disabled}
        tooltip={tooltip} />

    </div>;

  return tooltip ? <Tooltip content={tooltip}>{content}</Tooltip> : content;
}

/**
 * Browser engine + behaviour section of the registration cockpit.
 *
 * The engine is a per-run choice here; once a registration succeeds the
 * engine is stored on the account and the interactive "Open browser"
 * relaunches with the same engine/fingerprint.
 */
export function BrowserSection({
  provider,
  browserEngine,
  onBrowserEngineChange,
  headless,
  onHeadlessChange,
  realisticTyping,
  onRealisticTypingChange,
  humanDelays,
  onHumanDelaysChange,
  screenshotsOnError,
  onScreenshotsOnErrorChange,
  disabled
}: BrowserSectionProps) {
  const [engines, setEngines] = useState<EngineInfo[] | null>(null);
  const [engineBusy, setEngineBusy] = useState(false);
  const updateShardEngine = useRuntimeStore(s => s.updateShardEngine);

  const refreshEngines = () =>
    safeInvoke<{ engines: EngineInfo[] }>('get_browser_engines', {})
      .then(res => setEngines(res?.engines ?? null))
      .catch(() => undefined);

  useEffect(() => {
    let cancelled = false;
    safeInvoke<{ engines: EngineInfo[] }>('get_browser_engines', {})
      .then(res => { if (!cancelled) setEngines(res?.engines ?? null); })
      .catch(() => { if (!cancelled) setEngines(null); });
    return () => { cancelled = true; };
  }, []);

  const shardInfo = engines?.find(e => e.id === 'shardbrowser');
  const shardAvailable = shardInfo ? shardInfo.available : true;
  const engineSupported = provider === 'kiro_v2';

  // Poll while a background engine download is running.
  useEffect(() => {
    if (!shardInfo?.updating) return undefined;
    const id = setInterval(refreshEngines, 5000);
    return () => clearInterval(id);
  }, [shardInfo?.updating]);

  const handleUpdateEngine = async () => {
    setEngineBusy(true);
    try {
      await updateShardEngine(true);
      await refreshEngines();
    } finally {
      setEngineBusy(false);
    }
  };

  const engineButton = (id: BrowserEngineId, label: string, hint: string) => {
    const active = (browserEngine || 'cloakbrowser') === id;
    const blocked = !engineSupported || (id === 'shardbrowser' && !shardAvailable);
    const tooltip = !engineSupported
      ? t('autoReg.engineTab.kiroOnly')
      : id === 'shardbrowser' && !shardAvailable
        ? t('autoReg.engineTab.shardNotInstalled')
        : hint;
    const btn = (
      <ButtonBase
        type="button"
        disabled={disabled || blocked}
        onClick={() => onBrowserEngineChange(id)}
        className={cn(
          'flex-1 px-2 py-1.5 rounded-md text-[11px] font-semibold transition-colors border',
          active
            ? 'bg-indigo-500/15 border-indigo-500/40 text-indigo-300'
            : 'bg-white/[0.02] border-white/5 text-slate-400 hover:text-slate-200 hover:bg-white/5',
          (disabled || blocked) && 'opacity-50 cursor-not-allowed pointer-events-none'
        )}
      >
        {label}
      </ButtonBase>
    );
    return blocked ? <Tooltip content={tooltip}>{btn}</Tooltip> : btn;
  };

  return (
    <div className="grid gap-1 rounded-md bg-white/[0.02] p-2">
      <div className="flex items-center gap-2 px-0.5 pb-1">
        <span className="text-2xs uppercase font-medium text-slate-600 tracking-wider">
          {t('uiTexts.engineLabel')}
        </span>
      </div>
      <div className="flex gap-1">
        {engineButton(
          'cloakbrowser',
          'CloakBrowser',
          t('uiTexts.cloakDesc')
        )}
        {engineButton(
          'shardbrowser',
          'ShardBrowser',
          t('uiTexts.shardDesc')
        )}
      </div>
      {!engineSupported && (
        <p className="px-0.5 pt-0.5 text-2xs text-slate-500">
          {t('autoReg.engineTab.kiroOnly')}
        </p>
      )}
      {browserEngine === 'cloakbrowser' && (
        <div className="px-0.5 pt-0.5 space-y-0.5">
          <p className="text-2xs text-slate-500">
            {t('uiTexts.cloakDesc')}
          </p>
          <div className="flex items-center justify-between gap-2">
            <span className="text-2xs text-slate-500 truncate">
              {engines?.find(e => e.id === 'cloakbrowser')?.available
                ? t('autoReg.engineTab.cloakInstalled')
                : t('autoReg.engineTab.cloakMissing')}
            </span>
          </div>
        </div>
      )}
      {browserEngine === 'shardbrowser' && (
        <div className="px-0.5 pt-0.5 space-y-0.5">
          <p className="text-2xs text-slate-500">
            {t('uiTexts.shardDesc')}
          </p>
          <div className="flex items-center justify-between gap-2">
            <span className="text-2xs text-slate-500 truncate">
              {shardInfo?.updating
                ? t('autoReg.engineTab.engineDownloading')
                : shardInfo?.engineInstalled
                  ? `${t('autoReg.engineTab.engineInstalledVersion', { version: shardInfo.engineVersion ?? '' })}${shardInfo.fingerprints ? t('autoReg.engineTab.fingerprintsSuffix', { count: shardInfo.fingerprints }) : ''}`
                  : t('autoReg.engineTab.engineNotInstalled')}
              {shardInfo?.updateError ? (
                <span className="text-red-400"> · {t('uiTexts.errorLabel')}: {shardInfo.updateError}</span>
              ) : null}
            </span>
            <ButtonBase
              type="button"
              disabled={disabled || shardInfo?.updating || engineBusy}
              onClick={handleUpdateEngine}
              className="shrink-0 text-2xs font-semibold text-indigo-300 hover:text-indigo-200 disabled:opacity-50 cursor-pointer"
            >
              {shardInfo?.updating ? t('autoReg.engineTab.downloading') : shardInfo?.engineInstalled ? t('common.refresh') : t('autoReg.engineTab.downloadNow')}
            </ButtonBase>
          </div>
        </div>
      )}
      <div className="grid grid-cols-2 gap-x-3 gap-y-1 pt-1">
        <InlineToggle
          label={t('autoReg.engineTab.browserWindow')}
          checked={!headless}
          onChange={enabled => onHeadlessChange(!enabled)}
          disabled={disabled}
          tooltip={t('autoReg.engineTab.browserWindowTip')} />
        <InlineToggle
          label={t('autoReg.engineTab.realisticTyping')}
          checked={realisticTyping}
          onChange={onRealisticTypingChange}
          disabled={disabled}
          tooltip={t('autoReg.engineTab.realisticTypingTip')} />
        <InlineToggle
          label={t('autoReg.engineTab.humanDelays')}
          checked={humanDelays}
          onChange={onHumanDelaysChange}
          disabled={disabled}
          tooltip={t('autoReg.engineTab.humanDelaysTip')} />
        <InlineToggle
          label={t('autoReg.engineTab.errorScreenshots')}
          checked={screenshotsOnError}
          onChange={onScreenshotsOnErrorChange}
          disabled={disabled}
          tooltip={t('autoReg.engineTab.errorScreenshotsTip')} />
      </div>
    </div>
  );
}

interface LaunchSectionProps {
  provider: ProviderName;
  useRegistrationV2: boolean;
  onUseRegistrationV2Change: (enabled: boolean) => void;
  headless: boolean;
  speedMultiplier: number;
  onSpeedMultiplierChange: (value: number) => void;
  delayBetweenAccounts: number;
  onDelayBetweenAccountsChange: (value: number) => void;
  logVerbosity: LogVerbosity;
  onLogVerbosityChange: (level: LogVerbosity) => void;
  verificationCodeTimeout: number;
  onVerificationCodeTimeoutChange: (value: number) => void;
  oauthCallbackTimeout: number;
  onOauthCallbackTimeoutChange: (value: number) => void;
  allowAccessWait: number;
  onAllowAccessWaitChange: (value: number) => void;
  pageLoadTimeout: number;
  onPageLoadTimeoutChange: (value: number) => void;
  elementWaitTimeout: number;
  onElementWaitTimeoutChange: (value: number) => void;
  imapPollInterval: number;
  onImapPollIntervalChange: (value: number) => void;
  passwordLength: number;
  onPasswordLengthChange: (value: number) => void;
  cardsText?: string;
  onCardsTextChange?: (text: string) => void;
  kiroPlan?: string;
  onKiroPlanChange?: (plan: string) => void;
  disabled?: boolean;
}

/**
 * Execution parameters section of the registration cockpit:
 * speed/delays/password/logs + Kiro plan chips + timeouts + cards.
 */
export function LaunchSection({
  provider,
  useRegistrationV2,
  onUseRegistrationV2Change,
  headless,
  speedMultiplier,
  onSpeedMultiplierChange,
  delayBetweenAccounts,
  onDelayBetweenAccountsChange,
  logVerbosity,
  onLogVerbosityChange,
  verificationCodeTimeout,
  onVerificationCodeTimeoutChange,
  oauthCallbackTimeout,
  onOauthCallbackTimeoutChange,
  allowAccessWait,
  onAllowAccessWaitChange,
  pageLoadTimeout,
  onPageLoadTimeoutChange,
  elementWaitTimeout,
  onElementWaitTimeoutChange,
  imapPollInterval,
  onImapPollIntervalChange,
  passwordLength,
  onPasswordLengthChange,
  cardsText,
  onCardsTextChange,
  kiroPlan,
  onKiroPlanChange,
  disabled
}: LaunchSectionProps) {

  return (
    <div className="flex flex-col gap-2">
      <GlassCard className="p-2">
        <div className="grid grid-cols-2 gap-2">
          <Tooltip content={t('autoReg.engineTab.speedTip')}>
            <NumberInput
              label={t('autoReg.engineTab.speedLabel')}
              value={speedMultiplier}
              onChange={onSpeedMultiplierChange}
              min={0.5}
              max={2}
              step={0.1}
              unit="×"
              className="w-full" />
          </Tooltip>
          <Tooltip content={t('autoReg.engineTab.delayTip')}>
            <NumberInput
              label={t('autoReg.engineTab.delayLabel')}
              value={delayBetweenAccounts}
              onChange={onDelayBetweenAccountsChange}
              min={1}
              max={10}
              step={1}
              unit={t('common.secondsUnit')}
              className="w-full" />
          </Tooltip>
          <Tooltip content={t("autoReg.engineTab.passwordLengthTooltip")}>
            <NumberInput
              label={t('autoReg.engineTab.passwordLengthLabel')}
              value={passwordLength}
              onChange={onPasswordLengthChange}
              min={12}
              max={24}
              step={1}
              unit={t("autoReg.engineTab.symbolUnit")}
              className="w-full" />
          </Tooltip>
          <div className="flex flex-col gap-1">
            <span className="text-2xs uppercase font-medium text-slate-600 tracking-wider px-0.5">{t("autoReg.engineTab.logsLabel")}</span>
            <Select
              value={logVerbosity}
              onChange={(event) => onLogVerbosityChange(event.target.value as LogVerbosity)}
              options={LOG_VERBOSITY_OPTIONS.map(option => ({ value: option.value, label: t(option.labelKey) }))}
              disabled={disabled}
              shellClassName="h-8 rounded-md"
              className="h-full py-0 px-2 pr-8 text-xs" />
          </div>
        </div>
      </GlassCard>

      {/* Warning for OpenAI */}
      {provider === 'openai' && headless &&
        <div className="flex items-center gap-2 px-2 py-1 rounded-md bg-amber-500/10 border border-amber-500/20">
          <AlertTriangle className="w-3 h-3 text-amber-400 shrink-0" />
          <span className="text-[11px] text-amber-300">{t("autoReg.engineTab.openai_captcha")}

          </span>
        </div>
      }

      {/* ===== ADVANCED — collapsible groups, flat, minimal ===== */}
      <div className="flex flex-col">
        <CompactGroup title={t('autoReg.engineTab.timeoutsGroup')}>
          <div className="grid grid-cols-3 gap-x-2 gap-y-1">
            <NumberInput
              label={t('autoReg.engineTab.timeoutEmailLabel')}
              value={verificationCodeTimeout}
              onChange={onVerificationCodeTimeoutChange}
              min={60}
              max={180}
              step={10}
              unit={t('common.secondsUnit')}
              disabled={disabled}
              tooltip={t('autoReg.engineTab.timeoutEmailTip')} />

            <NumberInput
              label={t('autoReg.engineTab.timeoutOauthLabel')}
              value={oauthCallbackTimeout}
              onChange={onOauthCallbackTimeoutChange}
              min={30}
              max={180}
              step={10}
              unit={t('common.secondsUnit')}
              disabled={disabled}
              tooltip={t('autoReg.engineTab.timeoutOauthTip')} />

            <NumberInput
              label={t('autoReg.engineTab.timeoutAccessLabel')}
              value={allowAccessWait}
              onChange={onAllowAccessWaitChange}
              min={60}
              max={300}
              step={10}
              unit={t('common.secondsUnit')}
              disabled={disabled}
              tooltip={t('autoReg.engineTab.timeoutAccessTip')} />

            <NumberInput
              label={t('autoReg.engineTab.timeoutPageLabel')}
              value={pageLoadTimeout}
              onChange={onPageLoadTimeoutChange}
              min={2}
              max={15}
              step={1}
              unit={t('common.secondsUnit')}
              disabled={disabled}
              tooltip={t('autoReg.engineTab.timeoutPageTip')} />

            <NumberInput
              label={t('autoReg.engineTab.timeoutElementLabel')}
              value={elementWaitTimeout}
              onChange={onElementWaitTimeoutChange}
              min={1}
              max={10}
              step={1}
              unit={t('common.secondsUnit')}
              disabled={disabled}
              tooltip={t('autoReg.engineTab.timeoutElementTip')} />

            <NumberInput
              label={t('autoReg.engineTab.timeoutImapLabel')}
              value={imapPollInterval}
              onChange={onImapPollIntervalChange}
              min={0.5}
              max={5}
              step={0.5}
              unit={t('common.secondsUnit')}
              disabled={disabled}
              tooltip={t('autoReg.engineTab.timeoutImapTip')} />

          </div>
        </CompactGroup>

        {provider === 'fireworks' && onCardsTextChange &&
          <CompactGroup title={t('autoReg.engineTab.cardsGroup')}>
            <Textarea
              label={t('autoReg.engineTab.cardsFormatLabel')}
              value={cardsText || ''}
              onChange={(e) => onCardsTextChange?.(e.target.value)}
              placeholder={`4242424242424242|12|2026|123\n5555555555554444|01|2027|456`}
              rows={2}
              disabled={disabled}
              className="font-mono text-xs min-h-[60px]" />

            {cardsText &&
              <div className="mt-1 text-[11px] text-slate-500">
                {cardsText.split('\n').filter((l) => l.trim()).length} {t('autoReg.engineTab.cardsLoaded')}
              </div>
            }
          </CompactGroup>
        }

        {/* Kiro plan selection — only for kiro_v2, horizontal chips */}
        {provider === 'kiro_v2' && onKiroPlanChange &&
          <div className="border-t border-white/[0.06] py-1.5">
            <div className="text-[10px] font-semibold text-slate-600 tracking-wide pb-1.5">
              {t('uiTexts.kiroPlan')}
            </div>
            <div className="flex flex-wrap gap-1">
              {[
                { value: 'free', label: 'Free', sub: t('autoReg.engineTab.planFreeSub') },
                { value: 'pro', label: 'Pro', sub: '$20·1K' },
                { value: 'pro_plus', label: 'Pro+', sub: '$40·2K' },
                { value: 'pro_max', label: 'ProMax', sub: '$100·5K' },
                { value: 'power', label: 'Power', sub: '$200·10K' },
              ].map(opt => {
                const active = (kiroPlan || 'free') === opt.value;
                return (
                  <ButtonBase
                    key={opt.value}
                    type="button"
                    disabled={disabled}
                    onClick={() => onKiroPlanChange(opt.value)}
                    className={cn(
                      'flex items-center gap-1 px-2 py-1 rounded-md text-[10px] font-semibold transition-colors border',
                      active
                        ? 'bg-indigo-500/15 border-indigo-500/40 text-indigo-300'
                        : 'bg-white/[0.02] border-white/5 text-slate-400 hover:text-slate-200 hover:bg-white/5',
                      disabled && 'opacity-50 pointer-events-none',
                    )}
                  >
                    {opt.label}
                    <span className={cn('text-2xs font-normal', active ? 'text-indigo-400/80' : 'text-slate-600')}>
                      {opt.sub}
                    </span>
                  </ButtonBase>
                );
              })}
            </div>
            <p className="pt-1 text-2xs text-slate-600">
              {t('autoReg.engineTab.planCreditsLegend')}
            </p>
          </div>
        }
      </div>

      {/* Registration V2 badge (rare, bottom) */}
      {provider === 'aws' &&
        <GlassCard className="p-2">
          <div className="flex flex-col gap-1">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 min-w-0">
                <Settings2 className="w-3.5 h-3.5 text-indigo-400 shrink-0" />
                <span className="text-xs text-slate-300">{t("autoReg.engineTab.v2")}</span>
                <Badge variant="info" size="sm" withDot>{t("autoReg.engineTab.rust")}</Badge>
              </div>
              <Toggle
                label=""
                checked={useRegistrationV2}
                onChange={onUseRegistrationV2Change}
                disabled={disabled}
                tooltip={t('autoReg.engineTab.v2Tooltip')} />
            </div>
            <p className="pl-5 text-2xs text-slate-500">
              {t('autoReg.engineTab.v2Helper')}
            </p>
          </div>
        </GlassCard>
      }
    </div>);

}


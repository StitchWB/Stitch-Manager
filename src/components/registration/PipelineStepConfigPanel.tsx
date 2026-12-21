import { Pause, ToggleLeft, ToggleRight, ChevronLeft, Settings2 } from 'lucide-react';
import { t } from '@/lib/i18n';
import { PIPELINE_STEP_LABEL_KEYS, PROVIDER_PIPELINES } from '@/constants/providerPipelines';
import { Badge, GlassCard, IconButton, Button } from '@/components/ui';
import { cn } from '../../lib/utils';

export const STORAGE_KEY_ENABLED = 'pipeline-steps-enabled';
export const STORAGE_KEY_PAUSE = 'pipeline-steps-pause';

/**
 * Step ids repeat across provider pipelines (`signup`, `onboarding`, …), so
 * persisted overrides must always be namespaced by provider. The bare
 * `step.id` keys are legacy data only; writing them back would leak one
 * provider's scenario choices into every other provider.
 */
export function pipelineOverrideKey(provider: string, stepId: string): string {
  return `${provider}:${stepId}`;
}

/**
 * Convert one legacy global override into independent per-provider copies.
 * This preserves the user's pre-migration state without preserving the bug:
 * after migration, editing one provider no longer mutates the others.
 */
export function migrateLegacyStepOverride(
  overrides: Record<string, boolean>,
  stepId: string,
): Record<string, boolean> {
  const legacyValue = overrides[stepId];
  if (typeof legacyValue !== 'boolean') return overrides;

  const migrated = { ...overrides };
  for (const [provider, pipeline] of Object.entries(PROVIDER_PIPELINES)) {
    if (!pipeline.steps.some(step => step.id === stepId)) continue;
    const scopedKey = pipelineOverrideKey(provider, stepId);
    if (migrated[scopedKey] === undefined) {
      migrated[scopedKey] = legacyValue;
    }
  }
  delete migrated[stepId];
  return migrated;
}

/** Migrate every known bare step-id key in a stored override map. */
export function migrateLegacyOverrides(
  overrides: Record<string, boolean>,
): Record<string, boolean> {
  const stepIds = new Set(
    Object.values(PROVIDER_PIPELINES).flatMap(pipeline => pipeline.steps.map(step => step.id)),
  );
  let migrated = overrides;
  for (const stepId of stepIds) {
    migrated = migrateLegacyStepOverride(migrated, stepId);
  }
  return migrated;
}

export function loadEnabledOverrides(): Record<string, boolean> {
  try {
    const raw = localStorage.getItem(STORAGE_KEY_ENABLED);
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
}

export function saveEnabledOverrides(map: Record<string, boolean>) {
  try {
    localStorage.setItem(STORAGE_KEY_ENABLED, JSON.stringify(map));
  } catch {
    // Persistence is optional; the current run still uses the in-memory state.
  }
}

export function loadPauseOverrides(): Record<string, boolean> {
  try {
    const raw = localStorage.getItem(STORAGE_KEY_PAUSE);
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
}

export function savePauseOverrides(map: Record<string, boolean>) {
  try {
    localStorage.setItem(STORAGE_KEY_PAUSE, JSON.stringify(map));
  } catch {
    // Persistence is optional; the current run still uses the in-memory state.
  }
}

export interface PipelineStepOverride {
  id: string;
  label: string;
  enabled: boolean;
  pauseAfter: boolean;
  skippable: boolean;
}

// ─── Compact summary bar ──────────────────────────────────────────────────────

interface PipelineStepSummaryBarProps {
  steps: PipelineStepOverride[];
  onConfigure: () => void;
  disabled?: boolean;
}

/**
 * Renders a single-row scenario summary with explicit enabled-step count.
 * Used inside the bottom of CommandCenter on all tabs so it never takes
 * up the full panel height.
 */
export function PipelineStepSummaryBar({
  steps,
  onConfigure,
  disabled = false,
}: PipelineStepSummaryBarProps) {
  if (steps.length === 0) return null;

  const enabledCount = steps.filter(s => s.enabled).length;
  const activePauses = steps.filter(s => s.pauseAfter).length;

  return (
    <div className="shrink-0 flex items-center gap-2 px-3 py-1.5 border-t border-white/[0.06] bg-white/[0.01]">
      <span className="text-[10px] font-bold uppercase tracking-wide text-slate-500 shrink-0">
        {t('uiTexts.scenarioLabel')}
      </span>
      <div className="flex items-center gap-1 flex-1 min-w-0">
        <Badge variant="info" size="sm">{t('uiTexts.stepsEnabledBadge', { enabled: enabledCount, total: steps.length })}</Badge>
        {activePauses > 0 && (
          <Badge variant="warning" size="sm">{activePauses} {activePauses === 1 ? t('uiTexts.pauseSingular') : t('uiTexts.pausePlural')}</Badge>
        )}
      </div>
      <Button
        variant="ghost"
        size="xs"
        onClick={onConfigure}
        disabled={disabled}
        rightIcon={<Settings2 className="w-3 h-3" />}
        className="text-[10px] text-slate-400 hover:text-slate-200 shrink-0 px-1.5 py-0.5"
      >
        {t('uiTexts.configure')}
      </Button>
    </div>
  );
}

// ─── Full editor (replaces tab content area) ─────────────────────────────────

interface PipelineStepConfigPanelProps {
  provider: string;
  steps: PipelineStepOverride[];
  onChange: (steps: PipelineStepOverride[]) => void;
  onBack: () => void;
  disabled?: boolean;
}

/**
 * Full scenario editor — shown when user clicks "Настроить" in the summary bar.
 * It occupies the same scrollable area as a regular tab, so it doesn't add
 * extra height to the panel.
 */
export function PipelineStepConfigPanel({
  provider,
  steps,
  onChange,
  onBack,
  disabled = false,
}: PipelineStepConfigPanelProps) {
  if (steps.length === 0) return null;

  const activePauses = steps.filter(step => step.pauseAfter).length;
  const enabledCount = steps.filter(step => step.enabled).length;

  const toggleEnabled = (id: string) => {
    const next = steps.map(step => (step.id === id ? { ...step, enabled: !step.enabled } : step));
    const changed = next.find(step => step.id === id);
    if (changed) {
      const overrides = migrateLegacyOverrides(loadEnabledOverrides());
      overrides[pipelineOverrideKey(provider, id)] = changed.enabled;
      delete overrides[id];
      saveEnabledOverrides(overrides);
    }
    onChange(next);
  };

  const togglePause = (id: string) => {
    const next = steps.map(step => (step.id === id ? { ...step, pauseAfter: !step.pauseAfter } : step));
    const changed = next.find(step => step.id === id);
    if (changed) {
      const overrides = migrateLegacyOverrides(loadPauseOverrides());
      overrides[pipelineOverrideKey(provider, id)] = changed.pauseAfter;
      delete overrides[id];
      savePauseOverrides(overrides);
    }
    onChange(next);
  };

  return (
    <div className={cn('flex flex-col gap-2', disabled && 'opacity-60')}>
      {/* Header row */}
      <div className="flex items-center gap-2">
        <IconButton
          size="sm"
          variant="ghost"
          onClick={onBack}
          title={t('common.back')}
          aria-label={t('common.back')}
          className="p-1 text-slate-400 hover:text-slate-200"
        >
          <ChevronLeft className="w-3.5 h-3.5" />
        </IconButton>
        <div className="flex-1">
          <div className="text-xs font-semibold text-slate-200">{t('uiTexts.scenarioSteps')}</div>
          <div className="text-[10px] text-slate-500">
            {t('uiTexts.stepsSummary', { enabled: enabledCount, total: steps.length, pauses: activePauses })}
          </div>
        </div>
        <div className="flex items-center gap-1 shrink-0">
          <Badge variant="info" size="sm">{t('uiTexts.stepsEnabledBadge', { enabled: enabledCount, total: steps.length })}</Badge>
          {activePauses > 0 && (
            <Badge variant="warning" size="sm">{activePauses}</Badge>
          )}
        </div>
      </div>

      {/* Steps list */}
      <GlassCard className="p-0 overflow-hidden">
        <div className="divide-y divide-white/[0.04]">
          {steps.map((step, idx) => (
            <div
              key={step.id}
              className={cn(
                'flex items-center gap-2 px-3 py-2',
                step.enabled ? 'bg-white/[0.01]' : 'opacity-40'
              )}
            >
              <span className="text-2xs text-slate-600 w-4 shrink-0 text-right">{idx + 1}</span>
              <span className={cn(
                'w-1.5 h-1.5 rounded-full shrink-0',
                step.enabled ? 'bg-indigo-400' : 'bg-slate-700'
              )} />
              <span className={cn(
                'min-w-0 flex-1 text-xs',
                step.enabled ? 'text-slate-300' : 'text-slate-500 line-through'
              )}>
                {PIPELINE_STEP_LABEL_KEYS[step.id]
                  ? t(PIPELINE_STEP_LABEL_KEYS[step.id])
                  : step.label}
              </span>
              <div className="flex items-center gap-0.5 shrink-0">
                <IconButton
                  size="sm"
                  variant="ghost"
                  onClick={() => togglePause(step.id)}
                  disabled={disabled || !step.enabled}
                  title={step.pauseAfter ? t('uiTexts.unpauseStepTitle') : t('uiTexts.pauseStepTitle')}
                  aria-label={step.pauseAfter ? t('uiTexts.unpauseStepTitle') : t('uiTexts.pauseStepTitle')}
                  className={cn('p-1', step.pauseAfter ? 'text-amber-400' : 'text-slate-600 hover:text-slate-400')}
                >
                  <Pause className="w-3.5 h-3.5" />
                </IconButton>
                <IconButton
                  size="sm"
                  variant="ghost"
                  onClick={() => toggleEnabled(step.id)}
                  disabled={disabled || (!step.skippable && step.enabled)}
                  title={
                    !step.skippable && step.enabled
                      ? t('uiTexts.requiredStepTitle')
                      : step.enabled
                        ? t('uiTexts.disableStepTitle')
                        : t('uiTexts.enableStepTitle')
                  }
                  aria-label={
                    !step.skippable && step.enabled
                      ? t('uiTexts.requiredStepTitle')
                      : step.enabled
                        ? t('uiTexts.disableStepTitle')
                        : t('uiTexts.enableStepTitle')
                  }
                  className={cn('p-1', step.enabled ? 'text-emerald-400' : 'text-slate-600 hover:text-slate-400')}
                >
                  {step.enabled ? (
                    <ToggleRight className="w-3.5 h-3.5" />
                  ) : (
                    <ToggleLeft className="w-3.5 h-3.5" />
                  )}
                </IconButton>
              </div>
            </div>
          ))}
        </div>
      </GlassCard>

      <p className="text-[10px] text-slate-600 px-1">
        {t('uiTexts.pauseHint')}
      </p>
    </div>
  );
}

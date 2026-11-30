/**
 * Logging configuration and presets
 */

export type LogVerbosity = 'minimal' | 'normal' | 'verbose' | 'debug';

export const LOG_VERBOSITY_OPTIONS = [
  { value: 'minimal', labelKey: 'autoReg.logVerbosity.minimal' },
  { value: 'normal', labelKey: 'autoReg.logVerbosity.normal' },
  { value: 'verbose', labelKey: 'autoReg.logVerbosity.verbose' },
  { value: 'debug', labelKey: 'autoReg.logVerbosity.debug' },
] as const;

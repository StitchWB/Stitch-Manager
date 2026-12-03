/**
 * actionFeedback — единый механизм «ничто не умирает молча».
 * Каждая мутация плагина (worker thread, HTTP 200 = «worker стартовал»)
 * завершается строкой в action_status.recent[] — здесь маппинг
 * cmd → человеческие формулировки успеха/провала и извлечение
 * последней осмысленной строки вывода из payload.
 */

export interface ActionFeedbackCopy {
  okKey: string;
  failKey: string;
}

export const ACTION_FEEDBACK: Record<string, ActionFeedbackCopy> = {
  stack_start: {
    okKey: 'devboxPage.actOkStackStart',
    failKey: 'devboxPage.actFailStackStart',
  },
  stack_down: {
    okKey: 'devboxPage.actOkStackStop',
    failKey: 'devboxPage.actFailStackStop',
  },
  stack_full_down: {
    okKey: 'devboxPage.actOkStackStop',
    failKey: 'devboxPage.actFailStackStop',
  },
  ingress_control: {
    okKey: 'devboxPage.actOkIngress',
    failKey: 'devboxPage.actFailIngress',
  },
  issue_tokens: {
    okKey: 'devboxPage.actOkTokens',
    failKey: 'devboxPage.actFailTokens',
  },
  watchdog_control: {
    okKey: 'devboxPage.actOkWatchdog',
    failKey: 'devboxPage.actFailWatchdog',
  },
  profile_use: {
    okKey: 'devboxPage.actOkProfileUse',
    failKey: 'devboxPage.actFailProfileUse',
  },
  cockpit_open: {
    okKey: 'devboxPage.toastCockpitDone',
    failKey: 'devboxPage.actFailCockpit',
  },
};

const OUTPUT_KEYS = ['output', 'stdout', 'stderr', 'tail', 'error', 'message', 'reason'];

const NOISE_LINE = /^\s*(at\s|node:|webpack|webpack-internal)/;

function lastMeaningfulLine(text: string): string | null {
  const lines = text
    .split(/\r?\n/)
    .map(line => line.trim())
    .filter(line => line !== '' && !NOISE_LINE.test(line));
  if (lines.length === 0) return null;
  const line = lines[lines.length - 1];
  return line.length > 160 ? `${line.slice(0, 157)}…` : line;
}

/**
 * extractActionFailureLine — вытаскивает последнюю осмысленную строку
 * вывода из payload завершённого действия (output уже redacted на бэке).
 */
export function extractActionFailureLine(
  payload: Record<string, unknown> | null | undefined,
): string | null {
  if (!payload || typeof payload !== 'object') return null;
  for (const key of OUTPUT_KEYS) {
    const value = payload[key];
    if (typeof value === 'string' && value.trim() !== '') {
      const line = lastMeaningfulLine(value);
      if (line !== null) return line;
    }
    if (Array.isArray(value)) {
      const joined = value.filter(item => typeof item === 'string').join('\n');
      if (joined.trim() !== '') {
        const line = lastMeaningfulLine(joined);
        if (line !== null) return line;
      }
    }
  }
  return null;
}

export function actionFeedbackCopy(cmd: string): ActionFeedbackCopy | null {
  return ACTION_FEEDBACK[cmd] ?? null;
}

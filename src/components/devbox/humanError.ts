import { t } from '@/lib/i18n';

export interface HumanizeOptions {
  /**
   * plugin: ошибка относится к самому фоновому модулю (poll/invoke упал),
   * а не к машине за туннелем — совет про туннель здесь вводит в заблуждение.
   */
  plugin?: boolean;
}

/**
 * humanizeDevboxError — переводит сырые ошибки проб/подключения
 * ("HTTP 502", "ECONNREFUSED", таймауты) в однострочное человеческое
 * объяснение + следующий шаг. Правило: сырой {error} никогда не является
 * всем текстом сообщения — всегда смысловой префикс.
 */
export function humanizeDevboxError(
  raw: string | null | undefined,
  options?: HumanizeOptions,
): string {
  // граница backend→UI приносит undefined вместо null — падать нельзя
  const text = (raw ?? '').trim();
  if (options?.plugin === true) {
    return t('devboxPage.errPluginDown');
  }
  if (/HTTP\s?(502|530|1033)\b/i.test(text) || /\b(502|530|1033)\s*(error|status)?\s*$/i.test(text)) {
    return t('devboxPage.errTunnelWarming');
  }
  if (/econnrefused|connection refused|connect refused/i.test(text)) {
    return t('devboxPage.errConnectionRefused');
  }
  if (/timed?\s?out|timeout|etimedout|deadline exceeded/i.test(text)) {
    return t('devboxPage.errTimeout');
  }
  if (/fetch failed|network ?error|enotfound|eai_again|dns|no route|unreachable/i.test(text)) {
    return t('devboxPage.errNetwork');
  }
  return t('devboxPage.errGeneric', { error: text });
}

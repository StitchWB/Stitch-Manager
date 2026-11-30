import type { ModelInfo } from '../types/generated';
import { API_BASE_URL } from '../lib/backend/core/invoke';

type ChatRouteModel = Pick<ModelInfo, 'id' | 'provider' | 'ownedBy'> & { protocol?: string };

export function isVellyChatModel(model: ChatRouteModel | undefined): boolean {
  return model?.provider.toLowerCase() === 'velly' || model?.id.startsWith('velly/') === true;
}

export function isZaiChatModel(model: ChatRouteModel | undefined): boolean {
  return model?.provider.toLowerCase() === 'zai' || model?.ownedBy.toLowerCase() === 'zai';
}

/** rb/* virtual roles are native public models of the embedded AI gateway. */
export function isRbChatModel(model: ChatRouteModel | undefined): boolean {
  return model?.id.startsWith('rb/') === true;
}

/**
 * Web-bridge (web2api) family: providers whose ids start with ``web-``
 * (web-gemini, web-deepseek, ...). Models may also arrive with the
 * ``web-<provider>/<model>`` id prefix when the provider field is absent.
 */
export function isWebBridgeChatModel(model: ChatRouteModel | undefined): boolean {
  return resolveWebBridgeProvider(model) !== undefined;
}

/** Resolve the concrete web-bridge provider id for a model, if any. */
export function resolveWebBridgeProvider(model: ChatRouteModel | undefined): string | undefined {
  const provider = (model?.provider ?? '').toLowerCase();
  if (provider.startsWith('web-')) return provider;
  const id = (model?.id ?? '').toLowerCase();
  if (id.startsWith('web-') && id.includes('/')) return id.split('/')[0];
  return undefined;
}

/**
 * Pick the first usable model. Every catalog model is served by the embedded
 * backend (chat router or native gateway), so the first entry wins.
 */
export function selectPreferredChatModel<T extends ChatRouteModel>(
  models: T[],
): string | undefined {
  return models[0]?.id;
}

export function resolveChatCompletionsUrl(model: ChatRouteModel | undefined): string {
  if (isRbChatModel(model) || isVellyChatModel(model)) return `${API_BASE_URL}/v1/${model?.protocol === 'messages' ? 'messages' : 'chat/completions'}`;
  if (
    isZaiChatModel(model) ||
    model?.provider.toLowerCase() === 'qoder' ||
    isWebBridgeChatModel(model)
  ) {
    return `${API_BASE_URL}/api/v1/chat/completions`;
  }

  return `${API_BASE_URL}/v1/chat/completions`;
}

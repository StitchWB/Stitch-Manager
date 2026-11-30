import { describe, expect, it } from '@jest/globals';
import {
  isWebBridgeChatModel,
  isZaiChatModel,
  resolveChatCompletionsUrl,
  resolveWebBridgeProvider,
  selectPreferredChatModel,
} from '../../pages/chatRouting';

describe('chat routing', () => {
  it.each(['anthropic/sonnet', 'deepseek/flash', 'moonshot/kimi', 'antigravity/argon'])(
    'uses native Messages for Velly model %s when advertised by the catalog', id => {
      const model = { id: `velly/${id}`, provider: 'velly', ownedBy: 'velly', protocol: 'messages' };
      expect(resolveChatCompletionsUrl(model)).toBe('/v1/messages');
    }
  );
  it('routes Velly models to the backend gateway', () => {
    expect(resolveChatCompletionsUrl({
      id: 'velly/anthropic/claude-sonnet-5.5', provider: 'velly', ownedBy: 'velly',
    })).toBe('/v1/chat/completions');
  });

  it('routes Z.AI provider models to the FastAPI chat endpoint', () => {
    const model = {
      id: 'glm-4.5',
      provider: 'zai',
      ownedBy: 'zai',
      source: 'aiProxy',
    };

    expect(isZaiChatModel(model)).toBe(true);
    expect(resolveChatCompletionsUrl(model)).toBe('/api/v1/chat/completions');
  });

  it('routes Qoder models to the native Stitch endpoint', () => {
    const model = {
      id: 'qwen3-coder-plus',
      provider: 'qoder',
      ownedBy: 'qoder',
      source: 'aiProxy',
    };

    expect(resolveChatCompletionsUrl(model)).toBe('/api/v1/chat/completions');
  });

  it('routes web-gemini models to the FastAPI chat endpoint', () => {
    const model = {
      id: 'gemini-3.6-flash',
      provider: 'web-gemini',
      ownedBy: 'web-gemini',
      source: 'aiProxy',
    };

    expect(isWebBridgeChatModel(model)).toBe(true);
    expect(resolveWebBridgeProvider(model)).toBe('web-gemini');
    expect(resolveChatCompletionsUrl(model)).toBe('/api/v1/chat/completions');
  });

  it('routes web-deepseek models to the FastAPI chat endpoint', () => {
    const model = {
      id: 'deepseek-chat',
      provider: 'web-deepseek',
      ownedBy: 'web-deepseek',
      source: 'aiProxy',
    };

    expect(isWebBridgeChatModel(model)).toBe(true);
    expect(resolveWebBridgeProvider(model)).toBe('web-deepseek');
    expect(resolveChatCompletionsUrl(model)).toBe('/api/v1/chat/completions');
  });

  it('recognizes web-bridge models by id prefix', () => {
    const model = {
      id: 'web-gemini/gemini-3.6-flash',
      provider: 'unknown',
      ownedBy: 'unknown',
      source: 'aiProxy',
    };

    expect(isWebBridgeChatModel(model)).toBe(true);
    expect(resolveWebBridgeProvider(model)).toBe('web-gemini');
    expect(resolveChatCompletionsUrl(model)).toBe('/api/v1/chat/completions');
  });

  it('selects the first catalog model as the preferred default', () => {
    const models = [
      { id: 'gpt-4o-mini', provider: 'openai', ownedBy: 'openai' },
      { id: 'velly/anthropic/sonnet', provider: 'velly', ownedBy: 'velly' },
    ];

    expect(selectPreferredChatModel(models)).toBe('gpt-4o-mini');
  });

  it('returns no automatic selection for an empty catalog', () => {
    expect(selectPreferredChatModel([])).toBeUndefined();
  });

  it('routes other models to the embedded gateway chat endpoint', () => {
    const model = {
      id: 'gpt-4o-mini',
      provider: 'openai',
      ownedBy: 'openai',
      source: 'aiProxy',
    };

    expect(isZaiChatModel(model)).toBe(false);
    expect(resolveChatCompletionsUrl(model)).toBe('/v1/chat/completions');
  });
  it('routes rb/* roles to the embedded gateway and prefers them automatically', () => {
    const model = { id: 'rb/lead', provider: 'AI Gateway', ownedBy: 'gateway' };
    expect(resolveChatCompletionsUrl(model)).toBe('/v1/chat/completions');
    expect(selectPreferredChatModel([
      { id: 'gemini-3.7-flash', provider: 'google', ownedBy: 'google' },
      model,
    ])).toBe('gemini-3.7-flash');
    expect(selectPreferredChatModel([model])).toBe('rb/lead');
  });

});

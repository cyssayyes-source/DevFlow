import type { ProviderConfig } from './types';

export const PROVIDER_CATALOG = {
  openai: { name: 'OpenAI', protocol: 'openai-compatible', baseUrl: 'https://api.openai.com/v1' },
  deepseek: { name: 'DeepSeek', protocol: 'openai-compatible', baseUrl: 'https://api.deepseek.com/v1' },
  kimi: { name: 'Kimi (Moonshot)', protocol: 'openai-compatible', baseUrl: 'https://api.moonshot.cn/v1' },
  glm: { name: '智谱 GLM', protocol: 'openai-compatible', baseUrl: 'https://open.bigmodel.cn/api/paas/v4' },
  gemini: { name: 'Google Gemini', protocol: 'gemini', baseUrl: 'https://generativelanguage.googleapis.com/v1beta' },
  qwen: { name: '通义千问 (DashScope)', protocol: 'openai-compatible', baseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1' },
  anthropic: { name: 'Anthropic', protocol: 'anthropic', baseUrl: 'https://api.anthropic.com' },
  siliconflow: { name: '硅基流动 (SiliconFlow)', protocol: 'openai-compatible', baseUrl: 'https://api.siliconflow.cn/v1' },
  groq: { name: 'Groq', protocol: 'openai-compatible', baseUrl: 'https://api.groq.com/openai/v1' },
  mistral: { name: 'Mistral AI', protocol: 'openai-compatible', baseUrl: 'https://api.mistral.ai/v1' },
  xai: { name: 'xAI', protocol: 'openai-compatible', baseUrl: 'https://api.x.ai/v1' },
  'openai-compatible': { name: '自定义（OpenAI 兼容）', protocol: 'openai-compatible', baseUrl: '' },
} as const;

export function providerType(provider: ProviderConfig): keyof typeof PROVIDER_CATALOG {
  if (provider.providerType) return provider.providerType;
  if (provider.protocol === 'anthropic') return 'anthropic';
  if (provider.protocol === 'gemini') return 'gemini';
  try {
    const host = new URL(provider.baseUrl).hostname;
    if (host === 'api.openai.com') return 'openai';
    if (host === 'api.deepseek.com') return 'deepseek';
  } catch { /* A new custom provider does not have an address yet. */ }
  return 'openai-compatible';
}

export function retireProviderCredential(reference: string): void {
  // A failed metadata save must not invalidate the last persisted provider configuration.
  try {
    const data = JSON.parse(localStorage.getItem('devflow.workbench.v1') ?? 'null') as { settings?: { providers?: ProviderConfig[] } } | null;
    const providers = data?.settings?.providers;
    if (Array.isArray(providers) && !providers.some((provider) => provider.credentialRef === reference)) {
      void window.devflowDesktop?.removeProviderCredential(reference).catch(() => {});
    }
  } catch { /* The settings page reports persistence failures. */ }
}

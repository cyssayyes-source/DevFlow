export type ProviderConnectionRequest = {
  protocol: 'openai-compatible' | 'anthropic' | 'gemini';
  baseUrl: string;
  credentialEnv: string;
  apiKey?: string;
  credentialRef?: string;
  model?: string;
  operation?: 'list' | 'test';
};

export type { ProviderCredentialRequest, ProviderCredentialResult } from './providerCredentials.js';

export type ProviderConnectionBinding =
  | { ok: true; bindingId: string }
  | Extract<ProviderConnectionResult, { ok: false }>;

export type ProviderConnectionResult =
  | { ok: true; latencyMs: number; modelCount: number; models: string[] }
  | {
      ok: false;
      code:
        | 'invalid_config'
        | 'binding_invalid'
        | 'confirmation_pending'
        | 'missing_credential'
        | 'credential_storage'
        | 'insecure_url'
        | 'auth'
        | 'forbidden'
        | 'not_found'
        | 'rate_limited'
        | 'timeout'
        | 'network'
        | 'invalid_response'
        | 'http_error'
        | 'cancelled';
      status?: number;
    };

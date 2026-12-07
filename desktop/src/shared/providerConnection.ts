export type ProviderConnectionRequest = {
  protocol: 'openai-compatible' | 'anthropic';
  baseUrl: string;
  credentialEnv: string;
};

export type { ProviderCredentialRequest, ProviderCredentialResult } from './providerCredentials.js';

export type ProviderConnectionBinding =
  | { ok: true; bindingId: string }
  | Extract<ProviderConnectionResult, { ok: false }>;

export type ProviderConnectionResult =
  | { ok: true; latencyMs: number; modelCount: number }
  | {
      ok: false;
      code:
        | 'invalid_config'
        | 'binding_invalid'
        | 'confirmation_pending'
        | 'missing_credential'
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

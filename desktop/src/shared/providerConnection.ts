export type ProviderConnectionRequest = {
  protocol: 'openai-compatible' | 'anthropic';
  baseUrl: string;
  credentialEnv: string;
};

export type ProviderConnectionResult =
  | { ok: true; latencyMs: number; modelCount: number }
  | {
      ok: false;
      code:
        | 'invalid_config'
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

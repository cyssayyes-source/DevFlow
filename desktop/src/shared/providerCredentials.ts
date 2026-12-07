export type ProviderCredentialRequest = {
  protocol: 'openai-compatible' | 'anthropic' | 'gemini';
  baseUrl: string;
  apiKey: string;
};

export type ProviderCredentialResult =
  | { ok: true; credentialRef: string }
  | { ok: false; code: 'invalid_config' | 'credential_storage' };

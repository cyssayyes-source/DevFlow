export type GenerationCredentialSource =
  | { readonly kind: 'environment'; readonly name: string }
  | { readonly kind: 'vault'; readonly reference: string;
      readonly protocol: 'openai-compatible' | 'anthropic' | 'gemini'; readonly baseUrl: string };

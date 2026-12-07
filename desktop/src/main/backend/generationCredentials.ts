import type { GenerationCredentialSource } from '../../shared/generationCredentials.js';
import type { ProviderBinding } from '../../shared/generationDocuments.js';
import { checkContractJson } from './contractJson.js';
import { GenerationError } from './generationCodec.js';
import { freezeLifecycle } from './lifecycleCodec.js';
import { canonicalProfileEndpoint } from './profilesCodec.js';

const referencePattern = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
function fail(): never { throw new GenerationError('GENERATION_CONFIG_INVALID'); }

/** Validate metadata without reading a credential or turning a probe into a generation grant. */
export function generationCredentialSource(input: unknown): GenerationCredentialSource {
  try {
    if (typeof input === 'string') input = { kind: 'environment', name: input };
    checkContractJson(input, { maxBytes: 4096, maxDepth: 4, maxNodes: 32 });
    if (!input || typeof input !== 'object' || Array.isArray(input)) return fail();
    const value = input as Record<string, unknown>;
    if (value.kind === 'environment' && Object.keys(value).length === 2
      && typeof value.name === 'string' && value.name.length <= 256 && /^[A-Za-z_][A-Za-z0-9_]*$/.test(value.name)) {
      return freezeLifecycle({ kind: 'environment', name: value.name });
    }
    if (value.kind === 'vault' && Object.keys(value).length === 4 && typeof value.reference === 'string'
      && referencePattern.test(value.reference) && typeof value.baseUrl === 'string'
      && ['openai-compatible', 'anthropic', 'gemini'].includes(value.protocol as string)) {
      return freezeLifecycle({ kind: 'vault', reference: value.reference,
        protocol: value.protocol as 'openai-compatible' | 'anthropic' | 'gemini', baseUrl: canonicalProfileEndpoint(value.baseUrl) });
    }
    return fail();
  } catch { return fail(); }
}

export function requireGenerationCredentialTarget(source: GenerationCredentialSource,
  provider: Pick<ProviderBinding, 'api_profile' | 'endpoint' | 'purpose' | 'trusted_local_development'>): void {
  if (source.kind === 'environment') return;
  const protocol = provider.api_profile === 'openai.responses.v1' || provider.api_profile === 'deepseek.chat-completions.v1'
    ? 'openai-compatible' : null;
  if (provider.purpose !== 'generation' || provider.trusted_local_development !== false
    || source.protocol !== protocol || source.baseUrl !== canonicalProfileEndpoint(provider.endpoint)) fail();
}

export interface GenerationCredentialVault {
  read(reference: string, scope: { readonly protocol: 'openai-compatible' | 'anthropic' | 'gemini'; readonly baseUrl: string }): Promise<string>;
}

/** Invoked only after the original Send attempt is latched. Secrets never enter IPC state. */
export class GenerationCredentialReader {
  constructor(private readonly vault: GenerationCredentialVault,
    private readonly environment: (name: string) => string | undefined = (name) => process.env[name]) {}

  async read(input: GenerationCredentialSource, provider: ProviderBinding): Promise<string | undefined> {
    try {
      const source = generationCredentialSource(input);
      requireGenerationCredentialTarget(source, provider);
      return source.kind === 'environment' ? this.environment(source.name)
        : await this.vault.read(source.reference, { protocol: source.protocol, baseUrl: source.baseUrl });
    } catch { throw new GenerationError('GENERATION_CREDENTIAL_UNAVAILABLE'); }
  }
}

import type { GenerationAttemptView } from '../../shared/nativeGeneration.js';
import type { ProviderSecretStorage } from '../providerCredentials.js';
import { checkContractJson } from './contractJson.js';
import { EncryptedGenerationJournal } from './encryptedGenerationJournal.js';
import { GenerationCodec, GenerationError } from './generationCodec.js';
import { freezeLifecycle } from './lifecycleCodec.js';

export interface GenerationAttemptRecord {
  readonly fingerprint: string;
  readonly configId: string;
  readonly sendAttempted: boolean;
  readonly confirmationId: string | null;
  readonly view: GenerationAttemptView;
}
export interface GenerationAttemptJournalPort {
  load(): Promise<readonly GenerationAttemptRecord[]>;
  save(entries: readonly GenerationAttemptRecord[]): Promise<void>;
}
const ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/;
const UUID = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
function failure(): never { throw new GenerationError('GENERATION_ATTEMPT_STORAGE_FAILED'); }
function fields(value: unknown, names: readonly string[]): asserts value is Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).length !== names.length
    || Object.keys(value).some((key) => !names.includes(key))) failure();
}

/** Only identity and historical observations are restored, never a request body or Send authority. */
export function validateAttemptJournal(input: unknown): readonly GenerationAttemptRecord[] {
  try {
    checkContractJson(input, { maxBytes: 8 * 1024 * 1024, maxDepth: 64, maxNodes: 500_000 });
    if (!Array.isArray(input) || input.length > 256) failure();
    const codec = new GenerationCodec(), keys = new Set<string>(), handles = new Set<string>(), intents = new Set<string>();
    for (const value of input) {
      fields(value, ['fingerprint', 'configId', 'sendAttempted', 'confirmationId', 'view']);
      if (typeof value.fingerprint !== 'string' || !/^[a-f0-9]{64}$/.test(value.fingerprint)
        || typeof value.configId !== 'string' || !ID.test(value.configId) || typeof value.sendAttempted !== 'boolean'
        || (value.confirmationId !== null && (typeof value.confirmationId !== 'string' || !UUID.test(value.confirmationId)))) failure();
      const view = value.view;
      fields(view, ['requestId', 'handle', 'workspaceId', 'sessionId', 'outcome', 'status']);
      for (const key of ['requestId', 'workspaceId', 'sessionId']) {
        if (typeof view[key] !== 'string' || !ID.test(view[key] as string)) failure();
      }
      if (typeof view.handle !== 'string' || !UUID.test(view.handle) || keys.has(view.requestId as string)
        || handles.has(view.handle) || !['prepared', 'cancelled', 'not_sent', 'unknown', 'observed'].includes(view.outcome as string)) failure();
      keys.add(view.requestId as string); handles.add(view.handle);
      if (view.status !== null) {
        codec.validate('GenerationStatus', view.status);
        const status = (view as unknown as GenerationAttemptView).status!;
        const identity = `${status.intent.instance_id}:${status.intent.intent_id}`;
        if (intents.has(identity) || (status.run && (status.run.workspace_id !== view.workspaceId || status.run.session_id !== view.sessionId))
          || (status.confirmation_id !== null && status.confirmation_id !== value.confirmationId)) failure();
        intents.add(identity);
      } else if (view.outcome !== 'unknown' || value.confirmationId !== null) failure();
      if (value.confirmationId !== null && !value.sendAttempted) failure();
    }
    return freezeLifecycle(structuredClone(input)) as readonly GenerationAttemptRecord[];
  } catch { return failure(); }
}

export class GenerationAttemptJournal extends EncryptedGenerationJournal<GenerationAttemptRecord> implements GenerationAttemptJournalPort {
  constructor(directory: string, storage: ProviderSecretStorage) {
    super(directory, 'attempts.bin', storage, validateAttemptJournal, 'GENERATION_ATTEMPT_STORAGE_FAILED');
  }
}

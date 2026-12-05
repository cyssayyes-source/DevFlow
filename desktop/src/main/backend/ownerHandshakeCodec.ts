import { Ajv2020, type ValidateFunction } from 'ajv/dist/2020.js';
import { checkContractJson } from './contractJson.js';
import { lifecycleSchema } from './lifecycleContracts.generated.js';
import { DesktopLifecycleCodec, LifecycleError, type LifecycleKind, type Listening, type StartupRequest } from './lifecycleCodec.js';
import { ownerHandshakeSchema } from './ownerHandshakeContracts.generated.js';

export type OwnerStartupRequest = Omit<StartupRequest, 'protocol_version'> & {
  readonly protocol_version: 2;
  readonly owner_watch: { readonly transport: 'inherited_pipe'; readonly descriptor: 3 };
};
export type OwnerListening = Omit<Listening, 'protocol_version'> & {
  readonly protocol_version: 2;
  readonly owner_watch: { readonly transport: 'inherited_pipe'; readonly descriptor: 3; readonly verified: true };
};

let validators: ReadonlyMap<string, ValidateFunction> | undefined;
function compiled(): ReadonlyMap<string, ValidateFunction> {
  if (validators) return validators;
  const ajv = new Ajv2020({ strict: false, allErrors: false, ownProperties: true,
    coerceTypes: false, useDefaults: false, removeAdditional: false });
  ajv.addSchema(lifecycleSchema);
  ajv.addSchema(ownerHandshakeSchema);
  validators = new Map(['StartupRequest', 'Listening'].map((kind) => [kind,
    ajv.compile({ $ref: `${ownerHandshakeSchema.$id}#/$defs/${kind}` })]));
  return validators;
}

/** Only the private handshake changes version; authenticated HTTP remains desktop-v1. */
export class OwnerHandshakeCodec extends DesktopLifecycleCodec {
  readonly #ownerValidators = compiled();
  override validate(kind: LifecycleKind, value: unknown): void {
    if (kind !== 'StartupRequest' && kind !== 'Listening') { super.validate(kind, value); return; }
    try {
      checkContractJson(value);
      if (!this.#ownerValidators.get(kind)?.(value)) throw new Error();
    } catch { throw new LifecycleError('LIFECYCLE_INVALID_DOCUMENT'); }
  }
  override decode(kind: LifecycleKind, bytes: Uint8Array): unknown {
    if (!(bytes instanceof Uint8Array)) throw new LifecycleError('LIFECYCLE_INVALID_DOCUMENT');
    if ((kind === 'StartupRequest' || kind === 'Listening') && bytes.byteLength > 16384) throw new LifecycleError('HANDSHAKE_TOO_LARGE');
    return super.decode(kind, bytes);
  }
  override encode(kind: LifecycleKind, value: unknown): Buffer {
    const bytes = super.encode(kind, value);
    if ((kind === 'StartupRequest' || kind === 'Listening') && bytes.length > 16384) throw new LifecycleError('HANDSHAKE_TOO_LARGE');
    return bytes;
  }
}

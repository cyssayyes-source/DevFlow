import { isIP } from 'node:net';
import { Ajv2020, type ValidateFunction } from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
import { checkContractJson, decodeContractJson } from './contractJson.js';
import { frozenSchemas } from './frozenContracts.generated.js';
import type { MutationResult, ProfileHistory, ProfilePage, ProfileRecord, ProfilesDocuments, ProfilesKind, Proposal, RecordResult, RegisterRequest } from '../../shared/profileDocuments.js';
export type * from '../../shared/profileDocuments.js';
import { generationDependencySchemas, generationSchema } from './generationContracts.generated.js';
import { canonicalLifecycleJson, freezeLifecycle } from './lifecycleCodec.js';
import { profilesSchema } from './profilesContracts.generated.js';
import { logicalProfilesSchema } from './logicalProfilesContracts.generated.js';
import type { LogicalProfilesDocuments } from '../../shared/logicalProfileDocuments.js';
export type * from '../../shared/logicalProfileDocuments.js';
import { combinedProfilesSchema } from './combinedProfilesContracts.generated.js';
import { compactionProfilesSchema } from './compactionProfilesContracts.generated.js';
import type { CombinedProfilesDocuments, CompactionProfilesDocuments } from '../../shared/combinedProfileDocuments.js';
export type * from '../../shared/combinedProfileDocuments.js';

export const PROFILES_CAPABILITY = 'desktop-profiles.v1';
export const LOGICAL_PROFILES_CAPABILITY = 'desktop-profiles.v2';
export const COMBINED_PROFILES_CAPABILITY = 'desktop-profiles.v3';
export const COMPACTION_PROFILES_CAPABILITY = 'desktop-profiles.v4';
export const PROFILES_MAX_REQUEST_BYTES = 16_384;
export const PROFILES_MAX_RESPONSE_BYTES = 262_144;


export class ProfilesError extends Error {
  constructor(readonly code: string) { super(code); this.name = 'ProfilesError'; }
}

const kinds: readonly ProfilesKind[] = ['Proposal', 'RegisterRequest', 'RevokeRequest', 'GetRequest', 'ListRequest',
  'HistoryRequest', 'ProfileRecord', 'MutationReceipt', 'MutationResult', 'RecordResult', 'ProfilePage', 'ProfileHistory', 'Error'];
const responseKinds = new Set<ProfilesKind>(['ProfileRecord', 'MutationReceipt', 'MutationResult', 'RecordResult', 'ProfilePage', 'ProfileHistory']);
const schemas = { [PROFILES_CAPABILITY]: profilesSchema, [LOGICAL_PROFILES_CAPABILITY]: logicalProfilesSchema,
  [COMBINED_PROFILES_CAPABILITY]: combinedProfilesSchema, [COMPACTION_PROFILES_CAPABILITY]: compactionProfilesSchema };
type Protocol = keyof typeof schemas;
const validators = new Map<Protocol, ReadonlyMap<ProfilesKind, ValidateFunction>>();
function compiled(protocol: Protocol): ReadonlyMap<ProfilesKind, ValidateFunction> {
  const cached = validators.get(protocol);
  if (cached) return cached;
  const ajv = new Ajv2020({ strict: false, allErrors: false, ownProperties: true, validateFormats: true,
    coerceTypes: false, useDefaults: false, removeAdditional: false, loopRequired: 32, loopEnum: 32 });
  addFormats.default(ajv);
  for (const schema of frozenSchemas) ajv.addSchema(schema);
  for (const schema of generationDependencySchemas) ajv.addSchema(schema);
  ajv.addSchema(generationSchema);
  ajv.addSchema(profilesSchema);
  if (protocol === COMPACTION_PROFILES_CAPABILITY) ajv.addSchema(combinedProfilesSchema);
  const schema = schemas[protocol];
  if (protocol !== PROFILES_CAPABILITY) ajv.addSchema(schema);
  const result = new Map(kinds.map((kind) => [kind, ajv.compile({ $ref: `${schema.$id}#/$defs/${kind}` })]));
  validators.set(protocol, result);
  return result;
}

function limit(kind: ProfilesKind): number {
  if (!kinds.includes(kind)) throw new ProfilesError('PROFILES_INVALID_DOCUMENT');
  return responseKinds.has(kind) ? PROFILES_MAX_RESPONSE_BYTES : PROFILES_MAX_REQUEST_BYTES;
}
function exactNumbers(value: unknown): void {
  if (typeof value === 'number' && !Number.isSafeInteger(value)) throw new Error();
  if (value && typeof value === 'object') for (const child of Object.values(value)) exactNumbers(child);
}
function endpoint(value: string): void {
  // Inspect original authority/path. WHATWG URL would silently normalize IPs and dot segments.
  if (typeof value !== 'string' || value.length < 1 || value.length > 2048 || /[^!-~]|[\\?#%@]/.test(value)) throw new Error();
  const parsed = /^https:\/\/([^/]*)(.*)$/i.exec(value);
  if (!parsed) throw new Error();
  const authority = parsed[1]!, path = parsed[2]!;
  const ipv6 = /^\[([0-9a-fA-F:.]+)\](?::([0-9]+))?$/.exec(authority);
  const dnsOrIpv4 = /^([A-Za-z0-9.-]+)(?::([0-9]+))?$/.exec(authority);
  const host = (ipv6?.[1] ?? dnsOrIpv4?.[1])?.toLowerCase();
  const rawPort = ipv6?.[2] ?? dnsOrIpv4?.[2];
  if (!host || (rawPort !== undefined && (Number(rawPort) < 1 || Number(rawPort) > 65535))) throw new Error();
  const address = isIP(host);
  if (ipv6 ? address !== 6 : address === 6) throw new Error();
  if (address === 0) {
    const labels = host.split('.');
    if (host.length > 253 || labels.some((label) => !/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label))
      || labels.every((label) => /^[0-9]+$/.test(label)) || /^0x[0-9a-f]+$/.test(host)) throw new Error();
  }
  if (!/^(?:\/[A-Za-z0-9._~-]+)*\/?$/.test(path) || path.split('/').some((part) => part === '.' || part === '..')) throw new Error();
}

/** Match ProviderBinding's request canonicalization only; decoded historical records keep their original spelling. */
export function canonicalProfileEndpoint(value: string): string {
  try {
    endpoint(value);
    const parsed = new URL(value);
    let host = parsed.hostname;
    // CPython's pinned ipaddress version renders mapped IPv4 in dotted form.
    const mapped = /^\[::ffff:([a-f0-9]{1,4}):([a-f0-9]{1,4})\]$/.exec(host);
    if (mapped) {
      const high = Number.parseInt(mapped[1]!, 16), low = Number.parseInt(mapped[2]!, 16);
      host = `[::ffff:${high >>> 8}.${high & 255}.${low >>> 8}.${low & 255}]`;
    }
    return `${parsed.protocol}//${host}${parsed.port ? `:${parsed.port}` : ''}${parsed.pathname.replace(/\/+$/, '')}`;
  } catch { throw new ProfilesError('PROFILES_INVALID_DOCUMENT'); }
}
function recordFacts(record: ProfileRecord, protocol: Protocol): void {
  const proposal = record.proposal, binding = record.provider_binding, model = record.model_profile;
  endpoint(proposal.endpoint);
  if (proposal.config_id !== binding.config_id || proposal.provider_id !== binding.provider_id || proposal.endpoint !== binding.endpoint
    || proposal.credential_ref !== binding.credential_ref || binding.provider_id !== model.provider_id || binding.api_profile !== model.api_profile
    || binding.config_version !== model.config_version || proposal.model_id !== model.model_id || record.profile_version !== binding.config_version
    || binding.config_version !== (proposal.expected_version ?? 0) + 1) throw new Error();
  if (protocol !== PROFILES_CAPABILITY && model.capability_version !== record.policy.policy_id) throw new Error();
}
function invariants(kind: ProfilesKind, value: unknown, protocol: Protocol): void {
  if (kind === 'Proposal') endpoint((value as Proposal).endpoint);
  else if (kind === 'RegisterRequest') endpoint((value as RegisterRequest).proposal.endpoint);
  else if (kind === 'ProfileRecord') recordFacts(value as ProfileRecord, protocol);
  else if (kind === 'RecordResult' || kind === 'MutationResult') {
    const result = value as RecordResult;
    if (result.record) recordFacts(result.record, protocol);
    if (kind === 'MutationResult') {
      const receipt = (value as MutationResult).receipt, record = result.record;
      if ((receipt === null) !== (record === null) || (receipt && record && (receipt.config_id !== record.proposal.config_id
        || receipt.config_version !== record.profile_version || receipt.profile_sha256 !== record.profile_sha256))) throw new Error();
    }
  } else if (kind === 'ProfilePage') {
    const page = value as ProfilePage;
    for (const item of page.items) recordFacts(item, protocol);
    if (page.items.some((item, index) => item.status === 'historical'
      || (index > 0 && page.items[index - 1]!.proposal.config_id >= item.proposal.config_id))
      || (page.next_after !== null && (!page.items.length || page.next_after !== page.items.at(-1)!.proposal.config_id))) throw new Error();
  } else if (kind === 'ProfileHistory') {
    const page = value as ProfileHistory;
    for (const item of page.items) recordFacts(item, protocol);
    if (page.items.some((item, index) => item.proposal.config_id !== page.config_id
      || (index > 0 && page.items[index - 1]!.profile_version >= item.profile_version))
      || (page.next_after_version !== null && (!page.items.length || page.next_after_version !== page.items.at(-1)!.profile_version))) throw new Error();
  }
}

/** Offline document validation only; historical profiles are not silently upgraded or activated. */
class ProfilesDocumentCodec<Documents extends ProfilesDocuments> {
  readonly #validators: ReadonlyMap<ProfilesKind, ValidateFunction>;
  readonly #protocol: Protocol;

  constructor(protocol: Protocol) { this.#protocol = protocol; this.#validators = compiled(protocol); }

  validate<K extends ProfilesKind>(kind: K, value: unknown): void {
    try {
      const maximum = limit(kind);
      checkContractJson(value, { maxBytes: maximum, maxNodes: 100_000, maxDepth: 64 });
      if (!this.#validators.get(kind)?.(value)) throw new Error();
      exactNumbers(value);
      invariants(kind, value, this.#protocol);
      if (Buffer.byteLength(canonicalLifecycleJson(value), 'utf8') > maximum) throw new Error();
    } catch { throw new ProfilesError('PROFILES_INVALID_DOCUMENT'); }
  }

  encode<K extends ProfilesKind>(kind: K, value: unknown): Buffer {
    this.validate(kind, value);
    return Buffer.from(canonicalLifecycleJson(value), 'utf8');
  }

  decode<K extends ProfilesKind>(kind: K, bytes: Uint8Array): Documents[K] {
    let value: unknown;
    try {
      const maximum = limit(kind);
      if (!(bytes instanceof Uint8Array) || bytes.byteLength > maximum) throw new Error();
      value = decodeContractJson(new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes), {
        integerNumbersOnly: true, limits: { maxBytes: maximum, maxNodes: 100_000, maxDepth: 64 },
      });
    } catch { throw new ProfilesError('PROFILES_INVALID_DOCUMENT'); }
    this.validate(kind, value);
    return freezeLifecycle(value) as Documents[K];
  }
}

export class ProfilesCodec extends ProfilesDocumentCodec<ProfilesDocuments> {
  constructor() { super(PROFILES_CAPABILITY); }
}
export class LogicalProfilesCodec extends ProfilesDocumentCodec<LogicalProfilesDocuments> {
  constructor() { super(LOGICAL_PROFILES_CAPABILITY); }
}
export class CombinedProfilesCodec extends ProfilesDocumentCodec<CombinedProfilesDocuments> {
  constructor() { super(COMBINED_PROFILES_CAPABILITY); }
}

export class CompactionProfilesCodec extends ProfilesDocumentCodec<CompactionProfilesDocuments> {
  constructor() { super(COMPACTION_PROFILES_CAPABILITY); }
}

export { ProfilesCodec as ProfileCodec, ProfilesError as ProfileError };
export type ProfileKind = ProfilesKind;
export type ProfileDocuments = ProfilesDocuments;

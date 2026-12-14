import { createHmac, randomBytes, timingSafeEqual } from 'node:crypto';
import type { Readable, Writable } from 'node:stream';
import { DesktopLifecycleClient, type LifecycleClientOptions } from './lifecycleClient.js';
import { DesktopLifecycleCodec, LifecycleError, canonicalLifecycleJson, type Listening,
  type StartupRequest, type SupportedVersions } from './lifecycleCodec.js';
import { OwnerHandshakeCodec, type OwnerListening, type OwnerStartupRequest } from './ownerHandshakeCodec.js';

export const MAX_HANDSHAKE_BYTES = 16384;

/** Exactly one bounded frame; EOF is still required to exclude a second frame. */
export class LifecycleHandshakeDecoder {
  #buffer = Buffer.alloc(0);
  #complete = false;
  #failed = false;

  feed(chunk: Uint8Array): Buffer | null {
    if (this.#complete || this.#failed || !(chunk instanceof Uint8Array)) throw new LifecycleError('HANDSHAKE_CLOSED');
    if (this.#buffer.length + chunk.byteLength > MAX_HANDSHAKE_BYTES + 4) return this.fail('HANDSHAKE_TOO_LARGE');
    this.#buffer = Buffer.concat([this.#buffer, chunk]);
    if (this.#buffer.length < 4) return null;
    const size = this.#buffer.readUInt32BE(0);
    if (size < 1 || size > MAX_HANDSHAKE_BYTES || this.#buffer.length > size + 4) return this.fail('INVALID_HANDSHAKE_FRAME');
    if (this.#buffer.length !== size + 4) return null;
    const document = Buffer.from(this.#buffer.subarray(4));
    this.#buffer.fill(0);
    this.#buffer = Buffer.alloc(0);
    this.#complete = true;
    return document;
  }

  finish(): void {
    if (this.#failed) throw new LifecycleError('HANDSHAKE_CLOSED');
    if (!this.#complete) this.fail('INCOMPLETE_HANDSHAKE');
  }

  close(): void { this.#buffer.fill(0); this.#buffer = Buffer.alloc(0); this.#failed = true; }

  private fail(code: string): never { this.close(); throw new LifecycleError(code); }
}

export function encodeLifecycleHandshake(kind: 'StartupRequest' | 'Listening', value: unknown,
  codec = new DesktopLifecycleCodec()): Buffer {
  const document = codec.encode(kind, value);
  if (document.length < 1 || document.length > MAX_HANDSHAKE_BYTES) throw new LifecycleError('HANDSHAKE_TOO_LARGE');
  const frame = Buffer.allocUnsafe(4 + document.length);
  frame.writeUInt32BE(document.length, 0);
  document.copy(frame, 4);
  return frame;
}

export interface OwnedStartupPipes {
  readonly input: Writable;
  readonly output: Readable;
  /** Check the launcher's retained child/process handle, not a renderer-supplied PID. */
  readonly verifyChild: () => boolean;
}

/** One launch secret. Caller selects trusted executable/pipes and owns process supervision. */
export class StartupHandshake {
  readonly #codec: DesktopLifecycleCodec;
  #request: StartupRequest | OwnerStartupRequest | undefined;
  #consumed = false;

  constructor(supportedVersions: SupportedVersions, requiredCapabilities: readonly string[], protocolVersion: 1 | 2 = 1) {
    if (protocolVersion !== 1 && protocolVersion !== 2) throw new LifecycleError('PROTOCOL_INCOMPATIBLE');
    this.#codec = protocolVersion === 2 ? new OwnerHandshakeCodec() : new DesktopLifecycleCodec();
    this.#codec.validate('SupportedVersions', supportedVersions);
    this.#codec.validate('Capabilities', requiredCapabilities);
    const common = { launch_id: `launch_${randomBytes(16).toString('hex')}`,
      token: randomBytes(32).toString('hex'), supported_versions: structuredClone(supportedVersions),
      required_capabilities: [...requiredCapabilities] };
    this.#request = protocolVersion === 2 ? { ...common, protocol_version: 2,
      owner_watch: { transport: 'inherited_pipe', descriptor: 3 } } : { ...common, protocol_version: 1 };
    this.#codec.validate('StartupRequest', this.#request);
  }

  async exchange(pipes: OwnedStartupPipes, options: LifecycleClientOptions & { signal?: AbortSignal; handshakeTimeoutMs?: number | null } = {}): Promise<DesktopLifecycleClient> {
    if (this.#consumed || !this.#request) throw new LifecycleError('HANDSHAKE_CLOSED');
    const timeout = options.handshakeTimeoutMs === null ? null : options.handshakeTimeoutMs ?? 10_000;
    if (timeout !== null && (!Number.isSafeInteger(timeout) || timeout < 1 || timeout > 120_000)) throw new RangeError('Invalid handshake timeout');
    this.#consumed = true;
    const request = this.#request;
    this.#request = undefined;
    const decoder = new LifecycleHandshakeDecoder();
    let frame: Buffer | undefined;
    let document: Buffer | undefined;
    try {
      if (options.signal?.aborted) throw new LifecycleError('HANDSHAKE_CANCELLED');
      if (typeof pipes.verifyChild !== 'function' || pipes.verifyChild() !== true) throw new LifecycleError('HANDSHAKE_PEER_UNVERIFIED');
      frame = encodeLifecycleHandshake('StartupRequest', request, this.#codec);
      document = await new Promise<Buffer>((resolve, reject) => {
        let payload: Buffer | undefined;
        let finished = false;
        let readFinished = false;
        let writeFinished = false;
        const cleanup = () => {
          clearTimeout(timer);
          options.signal?.removeEventListener('abort', onAbort);
          pipes.output.removeListener('data', onData);
          pipes.output.removeListener('end', onEnd);
          pipes.output.removeListener('close', onClose);
          pipes.output.removeListener('error', onError);
          pipes.input.removeListener('error', onError);
        };
        const fail = (error: LifecycleError) => {
          if (finished) return;
          finished = true;
          payload?.fill(0);
          cleanup();
          reject(error);
        };
        const onError = () => fail(new LifecycleError('HANDSHAKE_PIPE_FAILED'));
        const onAbort = () => fail(new LifecycleError('HANDSHAKE_CANCELLED'));
        const onClose = () => { if (!finished && !readFinished) fail(new LifecycleError('INCOMPLETE_HANDSHAKE')); };
        const onData = (chunk: Buffer) => {
          try { payload = decoder.feed(chunk) ?? payload; }
          catch (error) { fail(error instanceof LifecycleError ? error : new LifecycleError('INVALID_HANDSHAKE_FRAME')); }
        };
        const complete = () => {
          if (finished || !readFinished || !writeFinished || !payload) return;
          finished = true;
          cleanup();
          resolve(payload);
        };
        const onEnd = () => {
          try {
            decoder.finish();
            if (!payload) throw new LifecycleError('INCOMPLETE_HANDSHAKE');
            readFinished = true;
            complete();
          } catch (error) { fail(error instanceof LifecycleError ? error : new LifecycleError('INVALID_HANDSHAKE_FRAME')); }
        };
        const timer = timeout === null ? undefined : setTimeout(() => fail(new LifecycleError('HANDSHAKE_TIMEOUT')), timeout);
        options.signal?.addEventListener('abort', onAbort, { once: true });
        pipes.output.on('data', onData);
        pipes.output.once('end', onEnd);
        pipes.output.once('close', onClose);
        pipes.output.once('error', onError);
        pipes.input.once('error', onError);
        if (options.signal?.aborted) { onAbort(); return; }
        pipes.input.end(frame, (error?: Error | null) => {
          if (error) { onError(); return; }
          writeFinished = true;
          complete();
        });
      });
      if (options.signal?.aborted) throw new LifecycleError('HANDSHAKE_CANCELLED');
      if (pipes.verifyChild() !== true) throw new LifecycleError('HANDSHAKE_PEER_UNVERIFIED');
      const response = this.#codec.decode('Listening', document) as Listening | OwnerListening;
      const compatible = Object.entries(request.supported_versions).every(([key, versions]) =>
        versions.includes(response.versions[key as keyof SupportedVersions]))
        && request.required_capabilities.every((capability) => response.capabilities.includes(capability));
      const { proof, ...unsigned } = response;
      const expected = createHmac('sha256', Buffer.from(request.token, 'hex'))
        .update(Buffer.from(`devflow-desktop-listening-v${request.protocol_version}\0`, 'ascii'))
        .update(canonicalLifecycleJson(unsigned), 'utf8').digest();
      if (request.launch_id !== response.launch_id || response.compatible !== compatible
        || !timingSafeEqual(expected, Buffer.from(proof, 'hex'))) throw new LifecycleError('HANDSHAKE_BINDING_MISMATCH');
      return new DesktopLifecycleClient({ host: response.host, port: response.port, token: request.token }, response,
        this.#codec, options);
    } catch (error) {
      if (error instanceof LifecycleError || error instanceof RangeError) throw error;
      throw new LifecycleError('HANDSHAKE_PIPE_FAILED');
    } finally {
      frame?.fill(0);
      document?.fill(0);
      decoder.close();
      pipes.input.destroy();
      pipes.output.destroy();
    }
  }
}

export interface SseFrame {
  readonly id: string;
  readonly event: string;
  readonly data: string;
}

export interface SseLimits {
  readonly maxChunkBytes: number;
  readonly maxLineBytes: number;
  readonly maxFrameBytes: number;
  readonly maxFramesPerChunk: number;
}

const DEFAULT_LIMITS: SseLimits = Object.freeze({
  maxChunkBytes: 256 * 1024,
  maxLineBytes: 256 * 1024,
  maxFrameBytes: 1024 * 1024,
  maxFramesPerChunk: 1024,
});

export class SseProtocolError extends Error {
  constructor(readonly code: 'SSE_LIMIT_EXCEEDED' | 'SSE_INVALID_UTF8' | 'SSE_CLOSED') {
    super(code);
    this.name = 'SseProtocolError';
  }
}

/** Byte-stream framing only. The caller must strictly validate JSON and v2 DTOs. */
export class BoundedSseDecoder {
  private readonly decoder = new TextDecoder('utf-8', { fatal: true });
  private readonly encoder = new TextEncoder();
  private readonly limits: SseLimits;
  private line = '';
  private lineBytes = 0;
  private frameBytes = 0;
  private pendingCR = false;
  private id = '';
  private event = '';
  private data: string[] = [];
  private closed = false;

  constructor(limits: Partial<SseLimits> = {}) {
    this.limits = Object.freeze({ ...DEFAULT_LIMITS, ...limits });
    if (Object.values(this.limits).some((value) => !Number.isSafeInteger(value) || value < 1)
      || this.limits.maxLineBytes > this.limits.maxFrameBytes) {
      throw new RangeError('Invalid SSE limits');
    }
  }

  push(chunk: Uint8Array): SseFrame[] {
    if (this.closed) throw new SseProtocolError('SSE_CLOSED');
    try {
      if (chunk.byteLength > this.limits.maxChunkBytes) throw new SseProtocolError('SSE_LIMIT_EXCEEDED');
      let decoded: string;
      try { decoded = this.decoder.decode(chunk, { stream: true }); }
      catch { throw new SseProtocolError('SSE_INVALID_UTF8'); }
      const frames: SseFrame[] = [];
      let start = 0;
      for (let index = 0; index < decoded.length; index += 1) {
        const character = decoded[index];
        if (this.pendingCR) {
          this.pendingCR = false;
          if (character === '\n') { start = index + 1; continue; }
        }
        if (character !== '\r' && character !== '\n') continue;
        this.append(decoded.slice(start, index));
        // Charge CR as CRLF even when LF arrives in the next chunk.
        this.frameBytes += character === '\r' ? 2 : 1;
        this.checkFrameLimit();
        this.consumeLine(frames);
        if (frames.length > this.limits.maxFramesPerChunk) throw new SseProtocolError('SSE_LIMIT_EXCEEDED');
        this.pendingCR = character === '\r';
        start = index + 1;
      }
      this.append(decoded.slice(start));
      return frames;
    } catch (error) {
      this.close();
      throw error;
    }
  }

  /** An unterminated frame is discarded at EOF, never treated as a committed event. */
  finish(): void {
    if (this.closed) return;
    try { this.decoder.decode(); }
    catch { throw new SseProtocolError('SSE_INVALID_UTF8'); }
    finally { this.close(); }
  }

  close(): void {
    this.closed = true;
    this.line = '';
    this.data = [];
    this.event = '';
    this.id = '';
  }

  private append(part: string): void {
    const bytes = this.encoder.encode(part).byteLength;
    this.lineBytes += bytes;
    this.frameBytes += bytes;
    if (this.lineBytes > this.limits.maxLineBytes) throw new SseProtocolError('SSE_LIMIT_EXCEEDED');
    this.checkFrameLimit();
    this.line += part;
  }

  private checkFrameLimit(): void {
    if (this.frameBytes > this.limits.maxFrameBytes) throw new SseProtocolError('SSE_LIMIT_EXCEEDED');
  }

  private consumeLine(frames: SseFrame[]): void {
    const line = this.line;
    this.line = '';
    this.lineBytes = 0;
    if (line === '') {
      if (this.data.length) frames.push(Object.freeze({ id: this.id, event: this.event, data: this.data.join('\n') }));
      // DevFlow requires an explicit id on every durable event; do not inherit it.
      this.id = '';
      this.event = '';
      this.data = [];
      this.frameBytes = 0;
      return;
    }
    if (line.startsWith(':')) return;
    const separator = line.indexOf(':');
    const field = separator < 0 ? line : line.slice(0, separator);
    let value = separator < 0 ? '' : line.slice(separator + 1);
    if (value.startsWith(' ')) value = value.slice(1);
    if (field === 'data') this.data.push(value);
    else if (field === 'event') this.event = value;
    else if (field === 'id' && !value.includes('\0')) this.id = value;
  }
}

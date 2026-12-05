import { createHash } from 'node:crypto';
import type { IpcMain, IpcMainInvokeEvent } from 'electron';
import type { ApprovalView } from '../../shared/humanInteraction.js';
import type { RunStoreState } from '../../shared/runProjection.js';
import type { ProjectionPage, ProjectionReadRequest } from '../../shared/projectionContent.js';
import type { ApprovalReviewRequest, ApprovalReviewResult } from '../../shared/approvalReview.js';
import { checkContractJson } from './contractJson.js';
import { canonicalLifecycleJson, DesktopLifecycleCodec } from './lifecycleCodec.js';
import { APPROVAL_DISPLAY_MAX_BYTES, decodeApprovalDisplay, verifyApprovalDisplay } from './approvalDisplayCodec.js';

interface Reader { readProjection(request: ProjectionReadRequest, signal: AbortSignal): Promise<ProjectionPage> }
const channel = 'backend:read-approval-review';
const fingerprint = (approval: ApprovalView) => createHash('sha256').update(canonicalLifecycleJson(approval)).digest('hex');
function valid(value: unknown): value is ApprovalReviewRequest {
  try { checkContractJson(value); } catch { return false; }
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const input = value as Record<string, unknown>;
  return Object.keys(input).length === 5 && Object.keys(input).every((key) => ['runId', 'approvalId', 'revision', 'version', 'bindingHash'].includes(key))
    && ['runId', 'approvalId'].every((key) => typeof input[key] === 'string' && /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(input[key] as string))
    && ['revision', 'version'].every((key) => Number.isSafeInteger(input[key]) && (input[key] as number) > 0)
    && typeof input.bindingHash === 'string' && /^[a-f0-9]{64}$/.test(input.bindingHash);
}

/** Complete verified display is a main-owned fact, never a renderer-supplied permission flag. */
export class ApprovalReviewIpc {
  readonly #codec = new DesktopLifecycleCodec();
  #reader: Reader | undefined;
  #renderer = new AbortController();
  #verified: string | undefined;
  #pending = false;
  #closed = false;
  constructor(private readonly ipc: Pick<IpcMain, 'handle' | 'removeHandler'>,
    private readonly validSender: (event: IpcMainInvokeEvent) => boolean,
    private readonly state: () => RunStoreState | undefined) {
    ipc.handle(channel, (event, ...args: unknown[]) => this.read(event, args));
  }
  bind(reader: Reader): void {
    if (this.#closed || this.#reader) throw new Error('APPROVAL_REVIEW_BINDING_EXISTS');
    this.#reader = reader;
  }
  verified(approval: ApprovalView): boolean {
    return !this.#closed && this.current(approval) && this.#verified === fingerprint(approval);
  }
  resetRenderer(): void {
    this.#renderer.abort(); this.#verified = undefined;
    if (!this.#closed) this.#renderer = new AbortController();
  }
  close(): void { this.#closed = true; this.resetRenderer(); this.#reader = undefined; this.ipc.removeHandler(channel); }
  private current(approval: ApprovalView): boolean {
    const state = this.state();
    return Boolean(state?.snapshot?.approval && !state.stale && state.selection.runId === approval.run_id
      && state.snapshot.run.id === approval.run_id && state.snapshot.run.status === 'waiting_approval'
      && state.snapshot.run.blocking_approval_id === approval.id && approval.status === 'pending'
      && fingerprint(state.snapshot.approval) === fingerprint(approval));
  }
  private async read(event: IpcMainInvokeEvent, args: unknown[]): Promise<ApprovalReviewResult> {
    if (!this.validSender(event) || args.length !== 1 || !valid(args[0])) return { ok: false, code: 'APPROVAL_REVIEW_INVALID' };
    const request = structuredClone(args[0]);
    if (this.#closed || !this.#reader) return { ok: false, code: 'APPROVAL_REVIEW_UNAVAILABLE' };
    const approval = this.state()?.snapshot?.approval;
    if (!approval || !this.current(approval) || approval.run_id !== request.runId || approval.id !== request.approvalId
      || approval.approval_revision !== request.revision || approval.version !== request.version || approval.binding_hash !== request.bindingHash
      || approval.review.arguments_display.mode !== 'reference') return { ok: false, code: 'APPROVAL_REVIEW_CHANGED' };
    if (this.#pending) return { ok: false, code: 'APPROVAL_REVIEW_BUSY' };
    const original = structuredClone(approval);
    const reference = approval.review.arguments_display.content_ref;
    if (reference.size_bytes > APPROVAL_DISPLAY_MAX_BYTES) return { ok: false, code: 'APPROVAL_REVIEW_FAILED' };
    this.#pending = true; this.#verified = undefined;
    const renderer = this.#renderer;
    const signal = AbortSignal.any([renderer.signal, AbortSignal.timeout(60_000)]);
    try {
      const bytes = Buffer.alloc(reference.size_bytes);
      let written = 0, offset = 0;
      let total: number | undefined, rule: number | undefined;
      for (;;) {
        if (signal.aborted) return { ok: false, code: 'APPROVAL_REVIEW_INTERRUPTED' };
        if (!this.current(original)) return { ok: false, code: 'APPROVAL_REVIEW_CHANGED' };
        const page = await this.#reader.readProjection({ run_id: original.run_id, artifact_id: reference.artifact_id,
          sha256: reference.sha256, offset, limit: 16_384 }, signal);
        this.#codec.validate('ProjectionPage', page);
        const points = [...page.text].length;
        const content = Buffer.from(page.text, 'utf8');
        if (page.run_id !== original.run_id || page.artifact_id !== reference.artifact_id || page.sha256 !== reference.sha256
          || page.size_bytes !== reference.size_bytes || page.classification !== 'redacted_projection' || page.offset !== offset
          || points > 16_384 || page.total_code_points > reference.size_bytes || written + content.length > bytes.length
          || (total !== undefined && total !== page.total_code_points) || (rule !== undefined && rule !== page.projection_rule_version)) throw new Error('Changed content');
        total = page.total_code_points; rule = page.projection_rule_version;
        content.copy(bytes, written); written += content.length; offset += points;
        if (offset > total || page.next_offset !== (offset < total ? offset : null)
          || page.truncated !== (page.next_offset !== null) || (page.next_offset !== null && points === 0)) throw new Error('Incomplete content');
        if (page.next_offset === null) break;
      }
      if (written !== reference.size_bytes || createHash('sha256').update(bytes).digest('hex') !== reference.sha256) throw new Error('Content digest mismatch');
      const document = decodeApprovalDisplay(bytes);
      verifyApprovalDisplay(document, { argumentsHash: original.review.arguments_hash, redactionPolicyVersion: original.review.redaction_policy_version });
      if (signal.aborted || renderer !== this.#renderer || !this.validSender(event)) return { ok: false, code: 'APPROVAL_REVIEW_INTERRUPTED' };
      if (!this.current(original)) return { ok: false, code: 'APPROVAL_REVIEW_CHANGED' };
      this.#verified = fingerprint(original);
      return { ok: true, request, document };
    } catch { return { ok: false, code: signal.aborted ? 'APPROVAL_REVIEW_INTERRUPTED' : 'APPROVAL_REVIEW_FAILED' }; }
    finally { this.#pending = false; }
  }
}

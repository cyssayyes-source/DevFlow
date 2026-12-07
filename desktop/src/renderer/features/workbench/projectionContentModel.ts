import type { ProjectionContentBridge, ProjectionContentReference, ProjectionPage } from '../../../shared/projectionContent.js';

interface ContentState {
  readonly phase: 'idle' | 'loading' | 'ready' | 'failed';
  readonly page: ProjectionPage | null;
  readonly offset: number;
  readonly code: string | null;
}

/** Retains one bounded page. Neither navigation nor late reads can append a different artifact. */
export class ProjectionContentModel {
  readonly #bridge: ProjectionContentBridge;
  readonly #runId: string;
  readonly #reference: ProjectionContentReference;
  readonly #listeners = new Set<() => void>();
  readonly limit = 16_384;
  #generation = 0;
  #metadata: { total: number; size: number; rule: number } | undefined;
  #state: ContentState = Object.freeze({ phase: 'idle', page: null, offset: 0, code: null });
  constructor(bridge: ProjectionContentBridge, runId: string, reference: ProjectionContentReference) {
    this.#bridge = bridge;
    this.#runId = runId;
    this.#reference = Object.freeze({ ...reference });
  }
  snapshot = (): ContentState => this.#state;
  subscribe = (listener: () => void): (() => void) => { this.#listeners.add(listener); return () => { this.#listeners.delete(listener); }; };
  cancel(): void {
    this.#generation += 1;
    this.update({ phase: 'idle', page: null, code: null, offset: 0 });
  }
  async load(offset = 0): Promise<void> {
    if (!Number.isSafeInteger(offset) || offset < 0 || (this.#metadata && offset > this.#metadata.total)) return;
    const generation = ++this.#generation;
    this.update({ phase: 'loading', page: null, code: null, offset });
    try {
      const result = await this.#bridge.readProjection({ run_id: this.#runId, artifact_id: this.#reference.artifact_id,
        sha256: this.#reference.sha256, offset, limit: this.limit });
      if (generation !== this.#generation) return;
      if (!result.ok) { this.update({ phase: 'failed', page: null, code: result.code, offset }); return; }
      const page = result.page;
      const points = [...page.text].length;
      const end = offset + points;
      if (page.run_id !== this.#runId || page.artifact_id !== this.#reference.artifact_id || page.sha256 !== this.#reference.sha256
        || page.classification !== 'redacted_projection' || page.offset !== offset
        || !Number.isSafeInteger(page.size_bytes) || page.size_bytes < 0
        || (this.#reference.size_bytes !== undefined && page.size_bytes !== this.#reference.size_bytes)
        || (this.#reference.total_code_points !== undefined && page.total_code_points !== this.#reference.total_code_points)
        || (this.#reference.projection_rule_version !== undefined && page.projection_rule_version !== this.#reference.projection_rule_version)
        || points > this.limit || !Number.isSafeInteger(page.total_code_points) || end > page.total_code_points
        || page.total_code_points > page.size_bytes || new TextEncoder().encode(page.text).length > page.size_bytes
        || page.next_offset !== (end < page.total_code_points ? end : null) || page.truncated !== (end < page.total_code_points)
        || (page.truncated && !points) || (this.#metadata && (page.total_code_points !== this.#metadata.total || page.size_bytes !== this.#metadata.size
          || page.projection_rule_version !== this.#metadata.rule))) {
        this.update({ phase: 'failed', page: null, offset, code: 'PROJECTION_CONTENT_CHANGED' }); return;
      }
      this.#metadata = { total: page.total_code_points, size: page.size_bytes, rule: page.projection_rule_version };
      this.update({ phase: 'ready', page: Object.freeze({ ...page }), offset, code: null });
    } catch {
      if (generation === this.#generation) this.update({ phase: 'failed', page: null, offset, code: 'PROJECTION_READ_FAILED' });
    }
  }
  private update(state: ContentState): void { this.#state = Object.freeze(state); for (const listener of this.#listeners) listener(); }
}

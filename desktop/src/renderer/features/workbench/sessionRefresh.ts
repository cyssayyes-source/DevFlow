import type { SessionView, WorkbenchBridge } from '../../../shared/workbench.js';

export type SessionRefreshResult = { readonly ok: true; readonly session: SessionView }
  | { readonly ok: false; readonly code: string };

/** Read one original Session without moving the visible catalog page or inferring current state from a receipt. */
export async function readSelectedSession(read: WorkbenchBridge['listSessions'],
  target: { readonly sessionId: string; readonly workspaceId: string }, current: () => boolean,
  now: () => number = () => performance.now()): Promise<SessionRefreshResult> {
  const deadline = now() + 5000, cursors = new Set<string>(), ids = new Set<string>();
  let cursor: string | undefined;
  try {
    for (let index = 0; index < 64; index++) {
      if (!current()) return { ok: false, code: 'WORKBENCH_SELECTION_CHANGED' };
      if (now() >= deadline) return { ok: false, code: 'WORKBENCH_SELECTION_LIMIT' };
      const reply = await read({ limit: 100, ...(cursor ? { cursor } : {}) });
      if (!current()) return { ok: false, code: 'WORKBENCH_SELECTION_CHANGED' };
      if (now() >= deadline) return { ok: false, code: 'WORKBENCH_SELECTION_LIMIT' };
      if (!reply.ok) return reply;
      const page = reply.page;
      if (!Array.isArray(page.items) || page.items.length > 100
        || page.items.some((item) => !item || typeof item.id !== 'string' || ids.has(item.id))
        || new Set(page.items.map((item) => item.id)).size !== page.items.length
        || (page.next_cursor !== null && (typeof page.next_cursor !== 'string' || !page.next_cursor
          || page.next_cursor.length > 2048 || cursors.has(page.next_cursor)))) return { ok: false, code: 'WORKBENCH_READ_FAILED' };
      const session = page.items.find((item) => item.id === target.sessionId);
      if (session) return session.workspace_id === target.workspaceId
        ? { ok: true, session: structuredClone(session) } : { ok: false, code: 'WORKBENCH_SELECTION_MISMATCH' };
      if (page.next_cursor === null) return { ok: false, code: 'WORKBENCH_SELECTION_NOT_FOUND' };
      for (const item of page.items) ids.add(item.id);
      cursors.add(page.next_cursor); cursor = page.next_cursor;
    }
    return { ok: false, code: 'WORKBENCH_SELECTION_LIMIT' };
  } catch { return { ok: false, code: 'WORKBENCH_READ_FAILED' }; }
}

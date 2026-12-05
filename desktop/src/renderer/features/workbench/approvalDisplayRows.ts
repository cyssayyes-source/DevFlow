import type { ApprovalDisplay } from '../../../shared/approvalDisplay.js';
import type { ReviewValue } from '../../../shared/humanInteraction.js';

export type ApprovalDisplayRow = { readonly kind: 'container'; readonly path: string; readonly type: 'object' | 'array'; readonly size: number }
  | { readonly kind: 'field'; readonly path: string; readonly value: ReviewValue };

/** A bounded preorder display preserves containers and numeric array order without rebuilding arguments. */
export function approvalDisplayRows(document: ApprovalDisplay): readonly ApprovalDisplayRow[] {
  const rows = new Map<string, ApprovalDisplayRow>();
  const children = new Map<string, string[]>();
  for (const item of document.containers) { rows.set(item.path, { kind: 'container', ...item }); children.set(item.path, []); }
  for (const item of document.fields) rows.set(item.path, { kind: 'field', ...item });
  for (const path of rows.keys()) if (path) children.get(path.slice(0, path.lastIndexOf('/')))!.push(path);
  for (const [path, paths] of children) {
    const parent = rows.get(path)!;
    paths.sort(parent.kind === 'container' && parent.type === 'array'
      ? (left, right) => Number(left.slice(path.length + 1)) - Number(right.slice(path.length + 1))
      : (left, right) => left < right ? -1 : left > right ? 1 : 0);
  }
  const ordered: ApprovalDisplayRow[] = [];
  const pending = [''];
  while (pending.length) {
    const path = pending.pop()!;
    ordered.push(rows.get(path)!);
    const paths = children.get(path) ?? [];
    for (let index = paths.length - 1; index >= 0; index -= 1) pending.push(paths[index]);
  }
  return ordered;
}

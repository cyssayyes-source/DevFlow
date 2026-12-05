import assert from 'node:assert/strict';
import { test } from 'node:test';
import { approvalDisplayRows } from '../src/renderer/features/workbench/approvalDisplayRows.ts';

test('complete display preorder retains empty containers, escaped keys, redactions and numeric array order', () => {
  const document = { containers: [{ path: '', type: 'object', size: 3 }, { path: '/items', type: 'array', size: 12 },
    { path: '/empty', type: 'object', size: 0 }],
  fields: [{ path: '/a~1b\n', value: { type: 'redacted', reason: 'credential' } },
    ...Array.from({ length: 12 }, (_, index) => ({ path: `/items/${11 - index}`, value: { type: 'number', value: 11 - index } }))] };
  const rows = approvalDisplayRows(document);
  assert.equal(rows.length, 16);
  assert.deepEqual(rows.slice(0, 4).map((row) => row.path), ['', '/a~1b\n', '/empty', '/items']);
  assert.deepEqual(rows.slice(4).map((row) => row.path), Array.from({ length: 12 }, (_, index) => `/items/${index}`));
  assert.equal(rows[1].value.reason, 'credential');
  assert.equal(rows[2].size, 0);
});

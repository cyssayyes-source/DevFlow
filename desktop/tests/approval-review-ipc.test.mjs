import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { ApprovalReviewIpc } from '../dist/electron/main/backend/approvalReviewIpc.js';
import { referenceApprovalState } from './human-interaction-fixtures.mjs';

const channel = 'backend:read-approval-review';
function setup(t, bind = true) {
  const state = referenceApprovalState();
  const approval = state.snapshot.approval;
  const document = { format: 'devflow.approval-display.v1', arguments_hash: approval.review.arguments_hash,
    redaction_policy_version: approval.review.redaction_policy_version, complete: true,
    containers: [{ path: '', type: 'object', size: 2 }, { path: '/empty', type: 'object', size: 0 }],
    fields: [{ path: '/patch', value: { type: 'text', value: 'x'.repeat(16383) + '😀<img src=x onerror="window.injected=true">中文' } }] };
  const text = JSON.stringify(document), points = [...text];
  const reference = approval.review.arguments_display.content_ref;
  Object.assign(reference, { size_bytes: Buffer.byteLength(text), sha256: createHash('sha256').update(text).digest('hex') });
  const request = { runId: approval.run_id, approvalId: approval.id, revision: approval.approval_revision,
    version: approval.version, bindingHash: approval.binding_hash };
  const handlers = new Map(), sender = {};
  const page = (req) => {
    const text = points.slice(req.offset, req.offset + req.limit).join('');
    const end = req.offset + [...text].length;
    return { protocol_version: 1, run_id: req.run_id, ...reference, offset: req.offset,
      next_offset: end < points.length ? end : null, total_code_points: points.length, text,
      truncated: end < points.length, projection_rule_version: 1 };
  };
  const context = { state, sender, calls: [], respond: async (req) => page(req) };
  const reader = { readProjection: (req, signal) => { context.calls.push({ req, signal }); return context.respond(req, signal); } };
  const owner = new ApprovalReviewIpc({ handle: (name, handler) => handlers.set(name, handler), removeHandler: (name) => handlers.delete(name) },
    (event) => event === context.sender, () => context.state);
  if (bind) owner.bind(reader);
  t.after(() => owner.close());
  return { owner, context, handlers, request, document, page, approval, reader,
    invoke: (...args) => handlers.get(channel)(sender, ...args) };
}

test('approval reader accepts only the selected current approval identity and no renderer permission flag', async (t) => {
  const { owner, context, handlers, request, invoke, reader } = setup(t, false);
  assert.equal((await invoke(request)).code, 'APPROVAL_REVIEW_UNAVAILABLE');
  owner.bind(reader);
  assert.equal((await handlers.get(channel)({}, request)).code, 'APPROVAL_REVIEW_INVALID');
  for (const change of [{ verified: true }, { path: 'C:/secret' }, { revision: 1.5 }, { bindingHash: 'wrong' }]) {
    assert.equal((await invoke({ ...request, ...change })).code, 'APPROVAL_REVIEW_INVALID');
  }
  for (const change of [{ runId: 'other' }, { approvalId: 'other' }, { version: request.version + 1 }]) {
    assert.equal((await invoke({ ...request, ...change })).code, 'APPROVAL_REVIEW_CHANGED');
  }
  assert.equal(context.calls.length, 0);
  assert.throws(() => owner.bind(reader), /APPROVAL_REVIEW_BINDING_EXISTS/);
});

test('complete Unicode pages, byte digest, original arguments and policy bind the main-owned proof', async (t) => {
  const { owner, context, request, invoke, document, approval } = setup(t);
  assert.equal(owner.verified(approval), false);
  assert.deepEqual(await invoke(request), { ok: true, request, document });
  assert.ok(context.calls.length > 1);
  assert.equal(owner.verified(approval), true);
  context.state.stale = true;
  assert.equal(owner.verified(approval), false);
  context.state.stale = false;
  context.state.snapshot.approval.version += 1;
  assert.equal(owner.verified(approval), false);
});

test('wrong page bindings, lengths, digest and incomplete tree never grant approval proof', async (t) => {
  const { owner, context, request, invoke, approval, page } = setup(t);
  for (const change of [{ run_id: 'other' }, { artifact_id: 'other' }, { sha256: 'b'.repeat(64) }, { offset: 1 },
    { classification: 'restricted_raw' }, { size_bytes: 1 }, { next_offset: 1 }, { truncated: false }, { total_code_points: 1 }]) {
    context.respond = async (req) => ({ ...page(req), ...change });
    assert.equal((await invoke(request)).code, 'APPROVAL_REVIEW_FAILED');
    assert.equal(owner.verified(approval), false);
  }
  context.respond = async (req) => { const result = page(req); return { ...result, text: result.text.replace('xxx', 'yyy') }; };
  assert.equal((await invoke(request)).code, 'APPROVAL_REVIEW_FAILED');
  context.respond = async () => { throw new Error('Bearer secret C:/private'); };
  assert.deepEqual(await invoke(request), { ok: false, code: 'APPROVAL_REVIEW_FAILED' });
});

test('arguments and redaction policy changes invalidate the loaded document binding', async (t) => {
  for (const key of ['arguments_hash', 'redaction_policy_version']) {
    const { owner, approval, invoke, request } = setup(t);
    approval.review[key] = key === 'arguments_hash' ? (approval.review[key] === 'b'.repeat(64) ? 'c'.repeat(64) : 'b'.repeat(64)) : 'other_policy';
    assert.equal((await invoke(request)).code, 'APPROVAL_REVIEW_FAILED');
    assert.equal(owner.verified(approval), false);
  }
});

test('navigation aborts an old read and clears previously verified approval facts', async (t) => {
  const { owner, context, request, invoke, page, approval } = setup(t);
  assert.equal((await invoke(request)).ok, true);
  owner.resetRenderer();
  assert.equal(owner.verified(approval), false);
  let complete;
  context.respond = () => new Promise((resolve) => { complete = resolve; });
  const pending = invoke(request);
  assert.equal((await invoke(request)).code, 'APPROVAL_REVIEW_BUSY');
  const call = context.calls.at(-1);
  owner.resetRenderer();
  assert.equal(call.signal.aborted, true);
  complete(page(call.req));
  assert.equal((await pending).code, 'APPROVAL_REVIEW_INTERRUPTED');
  assert.equal(owner.verified(approval), false);
});

test('approval replacement during a page read stops further pages and withholds the document', async (t) => {
  const { context, request, invoke, page, owner, approval } = setup(t);
  context.respond = async (req) => { context.state.snapshot.approval.version += 1; return page(req); };
  assert.equal((await invoke(request)).code, 'APPROVAL_REVIEW_CHANGED');
  assert.equal(context.calls.length, 1);
  assert.equal(owner.verified(approval), false);
});

test('real A producer and registered K6 pages satisfy the C verifier with complete long patch and redaction', async (t) => {
  const root = fileURLToPath(new URL('../../', import.meta.url));
  const producer = JSON.parse(execFileSync(path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python'),
    [path.join(root, 'desktop/tests/approval-display-producer.py')], { cwd: root, encoding: 'utf8', timeout: 30_000,
      env: { ...process.env, PYTHONPATH: `${path.join(root, 'backend/src')}${path.delimiter}${root}`, PYTHONUTF8: '1' }, maxBuffer: 4 * 1024 * 1024 }));
  const { owner, context, request, invoke, approval } = setup(t);
  approval.run_id = 'run';
  context.state.selection.runId = 'run';
  context.state.snapshot.run.id = 'run';
  Object.assign(approval.review, { arguments_hash: producer.arguments.sha256, redaction_policy_version: producer.policy,
    arguments_display: { mode: 'reference', content_ref: producer.reference } });
  context.respond = async (req) => {
    assert.equal(req.run_id, 'run');
    assert.equal(req.artifact_id, producer.reference.artifact_id);
    const page = producer.pages.find((page) => page.offset === req.offset);
    assert.ok(page);
    return page;
  };
  const result = await invoke({ ...request, runId: 'run' });
  assert.equal(result.ok, true, JSON.stringify(result));
  assert.ok(context.calls.length >= 3);
  assert.equal(owner.verified(approval), true);
  assert.equal(result.document.fields.find((field) => field.path === '/operations/0/patch').value.value, '+中😀\n'.repeat(10000));
  assert.equal(result.document.fields.find((field) => field.path === '/api_key').value.type, 'redacted');
  assert.ok(result.document.containers.some((container) => container.path === '/empty' && container.size === 0));
  assert.equal(JSON.stringify(result.document).includes('private-fixture-value'), false);
});

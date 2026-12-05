import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { BackendContractError, checkContractJson } from '../dist/electron/main/backend/contractJson.js';
import { approvalDisplaySourceHashes } from '../dist/electron/main/backend/approvalDisplayContracts.generated.js';
import { decodeApprovalDisplay, validateApprovalDisplay, verifyApprovalDisplay } from '../dist/electron/main/backend/approvalDisplayCodec.js';

const desktop = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const root = path.dirname(desktop);
const candidate = path.join(root, '.venv-contracts', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const python = process.env.DEVFLOW_CONTRACT_PYTHON ?? (existsSync(candidate) ? candidate : 'python');
const oracle = path.join(desktop, 'tests/approval-display-reference.py');
const options = { cwd: root, encoding: 'utf8', env: { ...process.env, PYTHONPATH: root, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' }, maxBuffer: 16 * 1024 * 1024 };
const hash = 'a'.repeat(64);
const base = (overrides = {}) => ({ format: 'devflow.approval-display.v1', arguments_hash: hash,
  redaction_policy_version: 'approval_policy_v1', complete: true,
  containers: [{ path: '', type: 'object', size: 2 }],
  fields: [{ path: '/empty', value: { type: 'text', value: '中文😀' } }, { path: '/secret', value: { type: 'redacted', reason: 'credential' } }], ...overrides });
const valid = base();
const encoded = (value) => new TextEncoder().encode(typeof value === 'string' ? value : JSON.stringify(value));
const treeAtDepth = (depth) => base({
  containers: Array.from({ length: depth }, (_, index) => ({ path: '/x'.repeat(index), type: 'object', size: 1 })),
  fields: [{ path: '/x'.repeat(depth), value: { type: 'null' } }],
});

function rejects(call, code = 'APPROVAL_DISPLAY_INVALID') { assert.throws(call, (error) => error instanceof BackendContractError && error.code === code); }

test('generated bundle is reproducible and hashes the schema and Python semantic source', async () => {
  execFileSync(process.execPath, [path.join(desktop, 'scripts/generate-approval-display-contracts.mjs'), '--check'], { cwd: desktop, encoding: 'utf8' });
  for (const [name, expected] of Object.entries(approvalDisplaySourceHashes)) {
    const text = (await readFile(path.join(root, name), 'utf8')).replaceAll('\r\n', '\n');
    assert.equal(createHash('sha256').update(text).digest('hex'), expected);
  }
});

test('valid complete objects, empty containers, nested arrays and redacted root pass', () => {
  validateApprovalDisplay(valid);
  const nested = { ...base({ containers: [{ path: '', type: 'object', size: 1 }, { path: '/items', type: 'array', size: 2 },
    { path: '/items/0', type: 'object', size: 0 }], fields: [{ path: '/items/1', value: { type: 'null' } }] }) };
  validateApprovalDisplay(nested);
  const redacted = base({ containers: [], fields: [{ path: '', value: { type: 'redacted', reason: 'project_secret' } }] });
  validateApprovalDisplay(redacted);
  validateApprovalDisplay(treeAtDepth(64));
  validateApprovalDisplay(base({ containers: [{ path: '', type: 'object', size: 2 }], fields: [
    { path: '/a~1b~0c', value: { type: 'number', value: 1.25 } }, { path: '/', value: { type: 'boolean', value: false } },
  ] }));
  assert.deepEqual(decodeApprovalDisplay(new TextEncoder().encode(JSON.stringify(valid))), valid);
});

test('structure, binding and exact integer failures are rejected', () => {
  for (const value of [
    base({ containers: [{ path: '', type: 'object', size: 1 }], fields: [...valid.fields, valid.fields[0]] }),
    base({ containers: [{ path: '', type: 'object', size: 1 }], fields: [{ path: '/orphan/x', value: { type: 'null' } }] }),
    base({ containers: [{ path: '', type: 'object', size: 1 }, { path: '/items', type: 'array', size: 2 }], fields: [{ path: '/items/1', value: { type: 'null' } }] }),
    base({ containers: [{ path: '', type: 'array', size: 1 }], fields: [{ path: '', value: { type: 'null' } }] }),
    base({ containers: [], fields: [{ path: '', value: { type: 'text', value: 'scalar root' } }] }),
    treeAtDepth(65),
    base({ containers: [{ path: '', type: 'object', size: 1 }], fields: [{ path: '/~2', value: { type: 'null' } }] }),
    base({ containers: [{ path: '', type: 'object', size: 1 }, { path: '/hidden', type: 'object', size: 0 }],
      fields: [{ path: '/hidden', value: { type: 'redacted', reason: 'credential' } }] }),
    base({ containers: [{ path: '', type: 'object', size: 1 }], fields: [{ path: '/secret', value: { type: 'redacted', reason: 'other' } }] }),
  ]) rejects(() => validateApprovalDisplay(value));
  rejects(() => verifyApprovalDisplay(valid, { argumentsHash: 'b'.repeat(64), redactionPolicyVersion: 'approval_policy_v1' }), 'APPROVAL_DISPLAY_BINDING_MISMATCH');
  rejects(() => verifyApprovalDisplay(valid, { argumentsHash: hash, redactionPolicyVersion: 'other_policy' }), 'APPROVAL_DISPLAY_BINDING_MISMATCH');
});

test('strict JSON rejects duplicate members, unsafe numbers, surrogates and decimal container sizes', () => {
  const text = JSON.stringify(valid);
  rejects(() => decodeApprovalDisplay(new TextEncoder().encode(text.replace('"complete":true', '"complete":true,"complete":true'))), 'DUPLICATE_JSON_KEY');
  for (const spelling of ['1.0', '1e0', '0e0']) {
    rejects(() => decodeApprovalDisplay(new TextEncoder().encode(text.replace('"size":2', `"size":${spelling}`))));
  }
  rejects(() => decodeApprovalDisplay(new TextEncoder().encode(text.replace('"size":2', '"size":9007199254740992'))), 'UNSAFE_JSON_NUMBER');
  rejects(() => decodeApprovalDisplay(new Uint8Array([0x7b, 0x22, 0x66, 0x6f, 0x72, 0x6d, 0x61, 0x74, 0x22, 0x3a, 0xc3, 0x28])));
  rejects(() => decodeApprovalDisplay(new TextEncoder().encode('\uFEFF' + text)), 'INVALID_JSON_DOCUMENT');
  rejects(() => decodeApprovalDisplay(encoded(text.replace('中文😀', '\\ud800'))), 'INVALID_JSON_SCALAR');
  rejects(() => decodeApprovalDisplay(new TextEncoder().encode('{"format":"devflow.approval-display.v1","arguments_hash":"' + hash + '"}')));
  assert.throws(() => checkContractJson({ value: 1 }, { maxBytes: 1, maxNodes: 10, maxDepth: 64 }), /JSON_LIMIT_EXCEEDED/);
});

test('document byte and logical-node limits reject rather than truncate', () => {
  const huge = base({ containers: [{ path: '', type: 'object', size: 1 }], fields: [{ path: '/text', value: { type: 'text', value: 'x'.repeat(8 * 1024 * 1024) } }] });
  rejects(() => decodeApprovalDisplay(new TextEncoder().encode(JSON.stringify(huge))));
  const fields = Array.from({ length: 65536 }, (_, index) => ({ path: `/f${index}`, value: { type: 'null' } }));
  validateApprovalDisplay(base({ containers: [{ path: '', type: 'object', size: fields.length - 1 }], fields: fields.slice(1) }));
  rejects(() => validateApprovalDisplay(base({ containers: [{ path: '', type: 'object', size: fields.length }], fields })));

  const exact = base({ containers: [{ path: '', type: 'object', size: 8 }],
    fields: Array.from({ length: 8 }, (_, index) => ({ path: `/f${index}`, value: { type: 'text', value: 'x'.repeat(1048576) } })),
  });
  const extra = encoded(exact).length - 8 * 1024 * 1024;
  exact.fields[7].value.value = exact.fields[7].value.value.slice(extra);
  const content = encoded(exact);
  assert.equal(content.length, 8 * 1024 * 1024);
  assert.deepEqual(decodeApprovalDisplay(content), exact);
  rejects(() => decodeApprovalDisplay(encoded(JSON.stringify(exact) + ' ')));
});

test('Python semantic oracle agrees on positive and negative documents', () => {
  const nested = base({ containers: [{ path: '', type: 'object', size: 1 }, { path: '/items', type: 'array', size: 2 },
    { path: '/items/0', type: 'object', size: 0 }], fields: [{ path: '/items/1', value: { type: 'null' } }] });
  const cases = [
    { kind: 'document', value: valid }, { kind: 'document', value: nested },
    { kind: 'document', value: treeAtDepth(64) }, { kind: 'document', value: treeAtDepth(65) },
    { kind: 'document', value: base({ containers: [{ path: '', type: 'object', size: 1 }], fields: [{ path: '/items/1', value: { type: 'null' } }] }) },
    { kind: 'document', value: base({ containers: [{ path: '', type: 'object', size: 1.5 }], fields: [{ path: '/x', value: { type: 'null' } }] }) },
    { kind: 'json', value: JSON.stringify(valid).replace('"size":2', '"size":1.0') },
    { kind: 'json', value: JSON.stringify(valid).replace('"size":2', '"size":1e0') },
    { kind: 'json', value: JSON.stringify(valid) },
    { kind: 'json', value: '\uFEFF' + JSON.stringify(valid) },
    { kind: 'json', value: JSON.stringify(valid).replace('"complete":true', '"complete":true,"complete":true') },
    ...['\n', '/\n'].map((path) => ({ kind: 'document', value: base({ containers: [{ path: '', type: 'object', size: 1 }],
      fields: [{ path, value: { type: 'null' } }] }) })),
    ...['1e-400', '0.100000000000000005', '0.10', '1e-1'].map((number) => ({ kind: 'json',
      value: JSON.stringify(base({ containers: [{ path: '', type: 'object', size: 1 }],
        fields: [{ path: '/number', value: { type: 'number', value: 0 } }] })).replace('"value":0', `"value":${number}`) })),
  ];
  const expected = cases.map((entry) => {
    try {
      if (entry.kind === 'json') decodeApprovalDisplay(encoded(entry.value));
      else validateApprovalDisplay(entry.value);
      return true;
    } catch (error) {
      if (!(error instanceof BackendContractError)) throw error;
      return false;
    }
  });
  const actual = JSON.parse(execFileSync(python, [oracle, '--cases'], { ...options, input: JSON.stringify(cases) }));
  assert.deepEqual(actual, expected);
});

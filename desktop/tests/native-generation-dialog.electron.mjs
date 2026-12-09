import assert from 'node:assert/strict';
import { app, BrowserWindow, dialog, screen } from 'electron';
import { NativeGenerationDialog } from '../dist/electron/main/backend/nativeGenerationDialog.js';
import { NativeGenerationBroker } from '../dist/electron/main/backend/generationBroker.js';
import { prepared, prepareRequest, status } from './generation-fixtures.mjs';

async function main() {
  const verifyFailureExit = process.argv.includes('--verify-failure-exit');
  await app.whenReady();
  const owner = new BrowserWindow({ show: !verifyFailureExit, width: 760, height: 420, title: 'DevFlow C78 native confirmation test',
    webPreferences: { sandbox: true, contextIsolation: true, nodeIntegration: false } });
  owner.setMenu(null);
  await owner.loadURL('data:text/html,<title>DevFlow C78 native confirmation test</title><h1>DevFlow</h1><p>Native confirmation test</p>');
  const document = {};
  const summary = prepared();
  let reads = 0, sends = 0;
  const native = new NativeGenerationDialog(() => owner.isDestroyed() ? null : ({ window: owner, document }), {
    showMessageBox: async (parent, options) => {
      console.log(JSON.stringify({ event: 'native_page_opening', page: options.message,
        buttons: options.buttons, lines: options.detail?.split('\n').length }));
      const result = await dialog.showMessageBox(parent, options);
      console.log(JSON.stringify({ event: 'native_page_returned', page: options.message,
        response: result.response, aborted: options.signal?.aborted }));
      return result;
    },
  }, screen);
  const broker = new NativeGenerationBroker({ instanceId: summary.instance_id,
    prepare: async () => summary, resolve: async () => status(),
    confirm: async () => { sends++; throw new Error('TEST_FORBIDS_UPLOAD'); },
    revoke: async () => { throw new Error('unused'); } }, {
    credentialBindings: [{ provider: summary.provider_binding, credentialEnv: 'TEST_C78_ABSENT_CREDENTIAL' }],
    context: () => ({ workspaceId: summary.workspace_id, sessionId: summary.session_id, canonicalRoot: summary.canonical_root,
      rootIdentity: summary.root_identity, confirmationScope: summary.intent.confirmation_scope }),
    readiness: async () => ({ instance_id: summary.instance_id, compatible: true, health: 'healthy', phase: 'ready', admission_open: true }),
    observeRun: async () => { throw new Error('unused'); }, showMessageBox: native.showMessageBox,
    readCredential: () => { reads++; throw new Error('TEST_FORBIDS_CREDENTIAL_READ'); },
    now: () => Date.parse(summary.created_at) + 1000,
  });
  const timeout = setTimeout(() => { native.close(); }, 120_000);
  try {
    if (verifyFailureExit) assert.fail('TEST_EXPECTED_ENTRY_FAILURE');
    const item = await broker.prepare(prepareRequest());
    console.log(JSON.stringify({ event: 'native_prompt_opening', credentialReads: reads, providerUploads: sends }));
    const result = await broker.confirm(item.handle);
    console.log(JSON.stringify({ event: 'native_result', result, credentialReads: reads, providerUploads: sends }));
    assert.deepEqual(result, { outcome: 'cancelled' });
    assert.equal(reads, 0); assert.equal(sends, 0);
    console.log(JSON.stringify({ event: 'native_cancel_verified', result, credentialReads: reads, providerUploads: sends }));
  } finally {
    clearTimeout(timeout); broker.close(); native.close();
    owner.destroy();
  }
}

void main().then(() => app.exit(0)).catch((error) => {
  console.error(error);
  process.exitCode = 1;
  app.exit(1);
});

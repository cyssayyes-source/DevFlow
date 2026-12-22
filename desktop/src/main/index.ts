import { app, BrowserWindow, ipcMain, net, protocol, safeStorage, session, type IpcMainInvokeEvent, type WebContents } from 'electron';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { isRendererPage, PRODUCTION_URL, registerRendererProtocol, rendererURL, secureSession } from './renderer.js';
import { ProviderConnectionBroker, type ProviderBindingDetails } from './providerConnection.js';
import { ProviderCredentialVault } from './providerCredentials.js';
import { WorkspaceDirectoryBroker } from './workspaceDirectory.js';
import { SkillSourcesIpc } from './backend/skillSourcesIpc.js';
import { OfflineModelSettings, offlineModelPreferences } from './offlineModelSettings.js';
import { OfflineModelIpc } from './offlineModelIpc.js';
import { ApplicationOfflineModelPicker } from './offlineModelPicker.js';
import { OfflineModelDownload } from './offlineModelDownload.js';
import { fetchOfflineModel } from './offlineModelHttp.js';
import { RunObservationBroker } from './backend/observationBroker.js';
import { RunControlIpc } from './backend/controlIpc.js';
import { ApplicationBackend } from './backend/applicationBackend.js';
import { ManagedExit } from './backend/managedExit.js';
import { ProjectionContentIpc } from './backend/projectionContentIpc.js';
import { RunPageIpc } from './backend/runPageIpc.js';
import { ApprovalReviewIpc } from './backend/approvalReviewIpc.js';
import { WorkbenchIpc } from './backend/workbenchIpc.js';
import { ConversationReadIpc } from './backend/conversationReadIpc.js';
import { WorkspaceValidationIpc } from './backend/workspaceValidationIpc.js';
import { MEMORY_CANDIDATES_CHANNEL } from './backend/memoryCandidates.js';
import type { MemoryCandidateResult } from '../shared/memoryCandidates.js';
import { LogicalGenerationIpc } from './backend/generationIpc.js';
import { GenerationCredentialReader } from './backend/generationCredentials.js';
import { GenerationProfileJournal } from './backend/generationProfileJournal.js';
import { GenerationAttemptJournal } from './backend/generationAttemptJournal.js';
import type { BackendLifecycleState } from '../shared/backendLifecycle.js';
import { AppDialogBroker } from './appDialog.js';

protocol.registerSchemesAsPrivileged([{ scheme: 'devflow', privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true } }]);
app.setName('DevFlow');
if (process.platform === 'win32') app.setAppUserModelId('com.devflow.desktop');

const entryURL = rendererURL(app.isPackaged ? undefined : process.env.DEVFLOW_RENDERER_URL);
const outputDirectory = fileURLToPath(new URL('../../', import.meta.url));
const preloadPath = fileURLToPath(new URL('../preload/index.cjs', import.meta.url));
const iconPath = resolve(entryURL === PRODUCTION_URL ? outputDirectory : resolve(app.getAppPath(), 'public'), 'assets', process.platform === 'win32' ? 'devflow.ico' : 'devflow.png');
let mainWindow: BrowserWindow | null = null;
let splashWindow: BrowserWindow | null = null;
const workspaceDirectories = new WorkspaceDirectoryBroker();
const skillSourceDirectories = new WorkspaceDirectoryBroker();
const appDialogs = new AppDialogBroker(ipcMain, () => mainWindow, validObservationSender);
const offlineModels = new OfflineModelIpc(ipcMain, validObservationSender,
  new OfflineModelSettings(offlineModelPreferences(resolve(app.getPath('userData'), 'offline-model'), safeStorage), undefined,
    new OfflineModelDownload(resolve(app.getPath('userData'), 'offline-model-files'), fetchOfflineModel), {
      client: () => applicationBackend?.localIndexClient(),
      confirmDownload: async () => {
        const owner = mainWindow;
        if (!owner || owner.isDestroyed()) return false;
        const chinese = app.getLocale().toLowerCase().startsWith('zh');
        const result = await appDialogs.request(owner, { kind: 'message', title: chinese ? '下载本地语义模型？' : 'Download local semantic model?',
          message: chinese ? 'sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2\n需要联网下载约 252 MB。'
            : 'sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2\nAn internet connection is required to download about 252 MB.',
          buttons: chinese ? ['取消', '下载'] : ['Cancel', 'Download'] });
        return !owner.isDestroyed() && !result.canceled && result.response === 1;
      },
    }),
  new ApplicationOfflineModelPicker(() => mainWindow, appDialogs, () => app.getLocale().toLowerCase().startsWith('zh')));
const providerCredentials = new ProviderCredentialVault(resolve(app.getPath('userData'), 'provider-credentials'), safeStorage);
const providerConnections = new ProviderConnectionBroker({ fetch: (url, options) => net.fetch(url, options),
  readCredential: (reference, request) => providerCredentials.read(reference, request) });
let credentialWrites = 0;
const runObservations = new RunObservationBroker();
const runControls = new RunControlIpc(ipcMain, validObservationSender);
const projectionContent = new ProjectionContentIpc(ipcMain, validObservationSender);
const runPages = new RunPageIpc(ipcMain, validObservationSender, () => runObservations.state,
  () => applicationBackend?.artifactTransport(), () => applicationBackend?.validationTransport());
const approvalReviews = new ApprovalReviewIpc(ipcMain, validObservationSender, () => runObservations.state);
let applicationBackend: ApplicationBackend | undefined;
const skillSources = new SkillSourcesIpc(ipcMain, validObservationSender, skillSourceDirectories,
  async (event) => {
    const owner = mainWindow;
    if (!owner || owner.isDestroyed() || event.sender !== owner.webContents
      || event.senderFrame !== owner.webContents.mainFrame || !isRendererPage(event.senderFrame.url, entryURL)) {
      return { canceled: true, filePaths: [] };
    }
    const chinese = app.getLocale().toLowerCase().startsWith('zh');
    const result = await appDialogs.request(owner, { kind: 'picker', title: chinese ? '选择技能目录' : 'Choose skills folder',
      message: chinese ? '选择包含技能的文件夹。' : 'Choose a folder containing skills.', pickerKind: 'directory', initialPath: process.env.USERPROFILE ?? process.env.HOME ?? 'C:\\' });
    return { canceled: result.canceled === true || result.response !== 1, filePaths: [...(result.filePaths ?? [])] };
  },
  () => applicationBackend?.skillSourcesTransport());
const workbench = new WorkbenchIpc(ipcMain, validObservationSender, workspaceDirectories,
  (write) => applicationBackend?.workbenchTransport(write));
const conversationReads = new ConversationReadIpc(ipcMain, validObservationSender,
  () => applicationBackend?.logicalObservationTransport() ?? applicationBackend?.observationTransport(),
  () => applicationBackend?.observationTransport());
const workspaceValidation = new WorkspaceValidationIpc(ipcMain, validObservationSender,
  () => applicationBackend?.workspaceValidationClient());
let memoryRenderer = new AbortController();
ipcMain.handle(MEMORY_CANDIDATES_CHANNEL, async (event, ...args: unknown[]): Promise<MemoryCandidateResult> => {
  const backend = applicationBackend;
  if (!validObservationSender(event) || args.length !== 1 || !backend) return { ok: false, code: 'MEMORY_UNAVAILABLE' };
  const owner = memoryRenderer;
  const result = await backend.manageMemoryCandidates(args[0], owner.signal);
  return owner === memoryRenderer && backend === applicationBackend && validObservationSender(event)
    ? result : { ok: false, code: 'MEMORY_UNAVAILABLE', uncertain: true };
});
let generationDocument = {};
const generation = new LogicalGenerationIpc(ipcMain, validObservationSender, () => applicationBackend?.logicalGenerationBackend(),
  () => mainWindow && !mainWindow.isDestroyed() ? generationDocument : null, new GenerationCredentialReader(providerCredentials),
  new GenerationProfileJournal(resolve(app.getPath('userData'), 'generation-profiles'), safeStorage),
  new GenerationAttemptJournal(resolve(app.getPath('userData'), 'generation-attempts'), safeStorage),
  async (options) => {
    const owner = mainWindow;
    if (!owner || owner.isDestroyed()) return { response: 0 };
    const result = await appDialogs.request(owner, { kind: 'message', title: 'DevFlow', message: options.message,
      detail: options.detail, buttons: options.buttons }, options.signal);
    return { response: result.canceled ? 0 : result.response };
  });
let managedExit: ManagedExit | undefined;
let exitAllowed = false;
let exitRequest: Promise<void> | undefined;
let statusRequests = 0;
let observationBound = false;
let controlBound = false;

function bindAvailableObservations(): void {
  const backend = applicationBackend;
  if (!backend) return;
  if (!observationBound) {
    const legacy = backend.observationTransport(), logical = backend.logicalObservationTransport();
    const transport = logical ?? legacy;
    if (!transport) return;
    runObservations.bind(transport, logical ? legacy : undefined);
    runPages.bind(() => runObservations.transport);
    approvalReviews.bind(backend);
    observationBound = true;
  }
  if (!controlBound) {
    const transport = backend.controlTransport();
    if (!transport) return;
    runControls.bind(transport, {
      state: () => runObservations.state,
      available: () => backend === applicationBackend && backend.controlTransport() === transport,
      recoveryAvailable: () => backend.state.capabilities.includes('run.recover'),
      readiness: (signal) => backend.controlReadiness(signal),
      refresh: () => runObservations.refresh(),
      referenceApprovalVerified: (approval) => approvalReviews.verified(approval),
    });
    controlBound = true;
  }
}

async function exitDialog(retry: boolean, state: BackendLifecycleState): Promise<boolean> {
  const owner = mainWindow;
  if (!owner || owner.isDestroyed()) return false;
  const chinese = app.getLocale().toLowerCase().startsWith('zh');
  const drainNames: Record<string, string> = chinese
    ? { graph_writers_stopped: '图写入', model_requests_stopped: '模型请求', processes_stopped: '工具进程',
      reservations_settled: '执行预留', business_flushed: '任务记录', checkpoint_flushed: '检查点', artifacts_flushed: '产物写入' }
    : { graph_writers_stopped: 'Graph writers', model_requests_stopped: 'Model requests', processes_stopped: 'Tool processes',
      reservations_settled: 'Execution reservations', business_flushed: 'Task records', checkpoint_flushed: 'Checkpoints', artifacts_flushed: 'Artifacts' };
  const pending = state.shutdown?.pendingDrain.map((name) => drainNames[name] ?? name).join(', ');
  const result = await appDialogs.request(owner, { kind: 'message', title: 'DevFlow',
    message: retry ? (chinese ? '尚未确认安全退出' : 'Safe shutdown is not yet confirmed')
      : (chinese ? '取消未结束任务并退出？' : 'Cancel unfinished tasks and exit?'),
    detail: retry ? `${chinese ? '未结束任务' : 'Unfinished tasks'}: ${state.shutdown?.activeRuns ?? '?'}\n${pending ?? (chinese ? '等待后端核实' : 'Waiting for backend verification')}`
      : (chinese ? '暂停、等待审批和等待回答的任务也会取消。已有文件修改会保留。' : 'Paused tasks and tasks waiting for approval or answers will also be cancelled. Existing file changes will be retained.'),
    buttons: chinese ? ['返回工作台', retry ? '重试退出' : '取消任务并退出'] : ['Return to workspace', retry ? 'Retry shutdown' : 'Cancel tasks and exit'],
  });
  return !owner.isDestroyed() && owner === mainWindow && !result.canceled && result.response === 1;
}

async function acknowledgeBackendCrash(): Promise<boolean> {
  const owner = mainWindow;
  if (!owner || owner.isDestroyed()) return false;
  const chinese = app.getLocale().toLowerCase().startsWith('zh');
  const result = await appDialogs.request(owner, { kind: 'message', title: 'DevFlow',
    message: chinese ? '后端已异常退出' : 'The backend has exited unexpectedly',
    detail: chinese ? '尚未确认任务安全终结。已有修改和未完成记录将保留，下次启动必须核对恢复。'
      : 'Safe task completion has not been confirmed. Existing changes and unfinished records are retained. The next startup must reconcile them.',
    buttons: chinese ? ['返回工作台', '关闭桌面'] : ['Return to workspace', 'Close desktop'] });
  return !owner.isDestroyed() && owner === mainWindow && !result.canceled && result.response === 1;
}

function requestApplicationExit(): void {
  if (exitAllowed || exitRequest) return;
  exitRequest = (async () => {
    if (managedExit && !await managedExit.request()) return;
    workspaceDirectories.resetRenderer();
    skillSources.close();
    workbench.close();
    conversationReads.close();
    workspaceValidation.close();
    memoryRenderer.abort();
    ipcMain.removeHandler(MEMORY_CANDIDATES_CHANNEL);
    projectionContent.close();
    runPages.close();
    approvalReviews.close();
    generation.close();
    await offlineModels.close();
    appDialogs.close();
    await runControls.close();
    await runObservations.close();
    exitAllowed = true;
    app.quit();
  })().catch(() => { console.error('DevFlow shutdown could not be confirmed.'); })
    .finally(() => { exitRequest = undefined; });
}

function showMainWindow() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
}

function restrictNavigation(contents: WebContents) {
  contents.on('will-navigate', (event, url) => { if (!isRendererPage(url, entryURL)) event.preventDefault(); });
  contents.on('will-redirect', (event, url) => { if (!isRendererPage(url, entryURL)) event.preventDefault(); });
  contents.on('will-frame-navigate', (event) => { if (!event.isMainFrame || !isRendererPage(event.url, entryURL)) event.preventDefault(); });
  contents.on('will-attach-webview', (event) => event.preventDefault());
  contents.setWindowOpenHandler(({ url }) => {
    if (isRendererPage(url, entryURL) && new URL(url).searchParams.get('view') === 'splash') openSplash(url);
    return { action: 'deny' };
  });
}

function invalidateGenerationDocument(): void {
  appDialogs.cancelPending();
  offlineModels.resetRenderer();
  workspaceValidation.resetRenderer();
  memoryRenderer.abort();
  memoryRenderer = new AbortController();
  generationDocument = {};
  generation.resetRenderer();
}

function openSplash(url: string) {
  if (splashWindow && !splashWindow.isDestroyed()) { splashWindow.focus(); return; }
  const window = new BrowserWindow({ width: 1100, height: 720, show: false, title: 'DevFlow', icon: iconPath, backgroundColor: '#F1F2F4', webPreferences: { nodeIntegration: false, contextIsolation: true, sandbox: true } });
  splashWindow = window;
  window.setMenu(null);
  restrictNavigation(window.webContents);
  window.on('closed', () => { splashWindow = null; });
  void window.loadURL(url).then(() => { if (!window.isDestroyed()) window.show(); }).catch(() => { if (!window.isDestroyed()) window.close(); });
}

async function createMainWindow() {
  const window = new BrowserWindow({
    width: 1440, height: 900, minWidth: 640, minHeight: 480, show: false,
    title: 'DevFlow', icon: iconPath, backgroundColor: '#F6F6F7',
    webPreferences: { preload: preloadPath, nodeIntegration: false, contextIsolation: true, sandbox: true },
  });
  mainWindow = window;
  window.on('close', (event) => { if (!exitAllowed) { event.preventDefault(); requestApplicationExit(); } });
  window.setMenu(null);
  restrictNavigation(window.webContents);
  window.webContents.on('did-start-navigation', (_event, _url, isInPlace, isMainFrame) => {
  if (isMainFrame && !isInPlace) { invalidateGenerationDocument(); workspaceDirectories.resetRenderer(); skillSources.resetRenderer(); workbench.resetRenderer(); conversationReads.resetRenderer(); providerConnections.cancel(); runControls.resetRenderer(); runObservations.resetRenderer(); projectionContent.resetRenderer(); runPages.resetRenderer(); approvalReviews.resetRenderer(); }
  });
  window.webContents.on('render-process-gone', () => { invalidateGenerationDocument(); workspaceDirectories.resetRenderer(); skillSources.resetRenderer(); workbench.resetRenderer(); conversationReads.resetRenderer(); providerConnections.cancel(); runControls.resetRenderer(); runObservations.resetRenderer(); projectionContent.resetRenderer(); runPages.resetRenderer(); approvalReviews.resetRenderer(); });
  window.on('closed', () => { invalidateGenerationDocument(); workspaceDirectories.resetRenderer(); skillSources.resetRenderer(); workbench.resetRenderer(); conversationReads.resetRenderer(); providerConnections.cancel(); runControls.resetRenderer(); runObservations.resetRenderer(); projectionContent.resetRenderer(); runPages.resetRenderer(); approvalReviews.resetRenderer(); mainWindow = null; if (splashWindow && !splashWindow.isDestroyed()) splashWindow.close(); });
  const startupURL = new URL(entryURL);
  startupURL.searchParams.set('startup', '1');
  await window.loadURL(startupURL.href);
  // Showing after load also works when a hidden window has not produced a paint event.
  showMainWindow();
  console.log('DevFlow desktop window is ready.');
}

ipcMain.handle('workspace:select-directory', async (event, ...args: unknown[]) => {
  const owner = mainWindow;
  if (args.length || !owner || owner.isDestroyed() || event.sender !== owner.webContents
    || event.senderFrame !== owner.webContents.mainFrame || !isRendererPage(event.senderFrame.url, entryURL)) {
    throw new Error('DIRECTORY_SELECTION_FAILED');
  }
  return workspaceDirectories.select(async () => {
    const chinese = app.getLocale().toLowerCase().startsWith('zh');
    const result = await appDialogs.request(owner, { kind: 'picker', title: chinese ? '选择工作区文件夹' : 'Choose workspace folder',
      message: chinese ? '选择项目所在的文件夹。' : 'Choose the folder containing your project.', pickerKind: 'directory', initialPath: process.env.USERPROFILE ?? process.env.HOME ?? 'C:\\' });
    return { canceled: result.canceled === true || result.response !== 1, filePaths: [...(result.filePaths ?? [])] };
  },
    () => owner === mainWindow && validObservationSender(event));
});

ipcMain.handle('workspace:cancel-directory', (event, ...args: unknown[]) => {
  if (!validObservationSender(event) || args.length) throw new Error('DIRECTORY_SELECTION_FAILED');
  workspaceDirectories.resetRenderer();
  appDialogs.cancelPending();
});

function validateProviderSender(event: IpcMainInvokeEvent) {
  if (!mainWindow || mainWindow.isDestroyed() || event.sender !== mainWindow.webContents
    || event.senderFrame !== mainWindow.webContents.mainFrame || !isRendererPage(event.senderFrame.url, entryURL)) {
    throw new Error('PROVIDER_CONNECTION_FAILED');
  }
}

async function confirmProviderBinding(owner: BrowserWindow, details: ProviderBindingDetails): Promise<boolean> {
  const chinese = app.getLocale().toLowerCase().startsWith('zh');
  const result = await appDialogs.request(owner, {
    kind: 'message',
    title: 'DevFlow',
    message: chinese ? '允许将此凭据发送到下面的地址一次吗？' : 'Send this credential to the address below once?',
    detail: `${details.protocol}\n${details.method ?? 'GET'} ${details.endpoint}\n\n${chinese ? '凭据环境变量' : 'Credential environment variable'}: ${details.credentialEnv}`,
    buttons: chinese ? ['取消', '允许一次'] : ['Cancel', 'Allow once'],
  });
  return !owner.isDestroyed() && owner === mainWindow && !result.canceled && result.response === 1;
}

ipcMain.handle('provider:prepare-connection', async (event, ...args: unknown[]) => {
  validateProviderSender(event);
  if (args.length !== 1) return { ok: false, code: 'invalid_config' };
  const owner = mainWindow!;
  return providerConnections.prepare(args[0], (details) => confirmProviderBinding(owner, details));
});

ipcMain.handle('provider:test-connection', async (event, ...args: unknown[]) => {
  validateProviderSender(event);
  if (args.length !== 1) return { ok: false, code: 'binding_invalid' };
  return providerConnections.test(args[0]);
});

ipcMain.handle('provider:cancel-connection', (event, ...args: unknown[]) => {
  validateProviderSender(event);
  if (args.length) throw new Error('PROVIDER_CONNECTION_FAILED');
  appDialogs.cancelPending();
  providerConnections.cancel();
});

ipcMain.handle('provider:save-credential', async (event, ...args: unknown[]) => {
  validateProviderSender(event);
  if (args.length !== 1) return { ok: false, code: 'invalid_config' };
  if (credentialWrites >= 4) return { ok: false, code: 'credential_storage' };
  credentialWrites += 1;
  try { return await providerCredentials.save(args[0]); }
  finally { credentialWrites -= 1; }
});

ipcMain.handle('provider:remove-credential', async (event, ...args: unknown[]) => {
  validateProviderSender(event);
  if (args.length !== 1 || credentialWrites >= 4) throw new Error('PROVIDER_CREDENTIAL_STORAGE_FAILED');
  credentialWrites += 1;
  try { await providerCredentials.remove(args[0]); }
  finally { credentialWrites -= 1; }
});

function validObservationSender(event: Pick<IpcMainInvokeEvent, 'sender' | 'senderFrame'>): boolean {
  return Boolean(mainWindow && !mainWindow.isDestroyed() && event.sender === mainWindow.webContents
    && event.senderFrame === mainWindow.webContents.mainFrame && isRendererPage(event.senderFrame.url, entryURL));
}

ipcMain.handle('backend:status', async (event, ...args: unknown[]) => {
  if (!validObservationSender(event) || args.length || statusRequests >= 8) throw new Error('BACKEND_STATUS_UNAVAILABLE');
  statusRequests += 1;
  try {
    const status: BackendLifecycleState = applicationBackend ? await applicationBackend.status()
      : { phase: 'unavailable', health: null, capabilities: [], code: 'BACKEND_NOT_STARTED', backendExit: null, shutdown: null, startupElapsedMs: null };
    bindAvailableObservations();
    if (!validObservationSender(event)) throw new Error('BACKEND_STATUS_UNAVAILABLE');
    return status;
  } finally { statusRequests -= 1; }
});

ipcMain.handle('backend:observe-run', (event, ...args: unknown[]) => {
  if (!validObservationSender(event) || args.length !== 1) return { ok: false, code: 'INVALID_OBSERVATION' };
  return runObservations.observe(args[0], (update) => {
    if (!validObservationSender(event)) throw new Error('INVALID_OBSERVATION');
    event.sender.send('backend:run-state', update);
  });
});
ipcMain.handle('backend:retry-run-observation', (event, ...args: unknown[]) => {
  if (!validObservationSender(event) || args.length !== 1) return { ok: false, code: 'INVALID_OBSERVATION' };
  if (!applicationBackend || applicationBackend.state.phase !== 'ready'
    || !applicationBackend.observationTransport() && !applicationBackend.logicalObservationTransport())
    return { ok: false, code: 'BACKEND_UNAVAILABLE' };
  return runObservations.retry(args[0]);
});
ipcMain.on('backend:ack-run-state', (event, ...args: unknown[]) => {
  if (validObservationSender(event) && args.length === 1) runObservations.acknowledge(args[0]);
});
ipcMain.on('backend:unobserve-run', (event, ...args: unknown[]) => {
  if (validObservationSender(event) && args.length === 1) runObservations.unobserve(args[0]);
});

if (!app.requestSingleInstanceLock()) {
  console.log('DevFlow is already running; activating its window.');
  app.quit();
} else {
  app.on('second-instance', showMainWindow);
  void app.whenReady().then(async () => {
    secureSession(session.defaultSession, entryURL);
    if (entryURL === PRODUCTION_URL) await registerRendererProtocol(resolve(outputDirectory));
    await createMainWindow();
    if (exitAllowed || exitRequest || !mainWindow || mainWindow.isDestroyed()) return;
    applicationBackend = new ApplicationBackend(app.isPackaged ? resolve(process.resourcesPath, 'backend-runtime')
      : resolve(app.getAppPath(), '.backend-runtime'), resolve(app.getPath('userData'), 'backend'), {
        mode: 'compaction_agent',
      });
    projectionContent.bind(applicationBackend);
    managedExit = new ManagedExit(applicationBackend, { confirm: (state) => exitDialog(false, state),
      acknowledgeCrash: acknowledgeBackendCrash,
      retry: (state) => exitDialog(true, state), progress: (waiting) => {
        if (mainWindow && !mainWindow.isDestroyed()) mainWindow.setProgressBar(waiting ? 2 : -1);
      } });
    void applicationBackend.start().then(() => {
      const state = applicationBackend!.state;
      console.log('DevFlow backend:', state.phase, state.health, state.code);
      bindAvailableObservations();
    });
    app.on('activate', () => { if (!mainWindow) void createMainWindow(); });
  }).catch(async (error: unknown) => {
    console.error('DevFlow desktop startup failed:', error);
    const owner = mainWindow;
    if (owner && !owner.isDestroyed()) {
      const message = app.getLocale().toLowerCase().startsWith('zh')
        ? 'DevFlow 无法启动。请检查应用文件后重试。' : 'DevFlow could not start. Check the application files and try again.';
      const html = `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>DevFlow</title><style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#f6f6f7;color:#242628;font:15px system-ui}main{max-width:460px;padding:36px}h1{font-size:20px}p{color:#73777c;line-height:1.7}</style><main><h1>DevFlow</h1><p>${message}</p><p>${app.getLocale().toLowerCase().startsWith('zh') ? '请关闭窗口，然后重新启动桌面客户端。' : 'Close this window and restart the desktop application.'}</p></main>`;
      await owner.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(html)}`).catch(() => undefined);
      if (!owner.isDestroyed()) owner.show();
      appDialogs.cancelPending();
      return;
    }
    app.exit(1);
  });
}
app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
app.on('before-quit', (event) => { if (!exitAllowed) { event.preventDefault(); requestApplicationExit(); } });

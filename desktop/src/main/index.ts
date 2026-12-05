import { app, BrowserWindow, dialog, ipcMain, net, protocol, session, type IpcMainInvokeEvent, type WebContents } from 'electron';
import { realpath, stat } from 'node:fs/promises';
import { basename, isAbsolute, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { isRendererPage, PRODUCTION_URL, registerRendererProtocol, rendererURL, secureSession } from './renderer.js';
import { ProviderConnectionBroker, type ProviderBindingDetails } from './providerConnection.js';
import { RunObservationBroker } from './backend/observationBroker.js';
import { RunControlIpc } from './backend/controlIpc.js';

protocol.registerSchemesAsPrivileged([{ scheme: 'devflow', privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true } }]);
app.setName('DevFlow');
if (process.platform === 'win32') app.setAppUserModelId('com.devflow.desktop');

const entryURL = rendererURL(app.isPackaged ? undefined : process.env.DEVFLOW_RENDERER_URL);
const outputDirectory = fileURLToPath(new URL('../../', import.meta.url));
const preloadPath = fileURLToPath(new URL('../preload/index.cjs', import.meta.url));
const iconPath = resolve(entryURL === PRODUCTION_URL ? outputDirectory : resolve(app.getAppPath(), 'public'), 'assets', process.platform === 'win32' ? 'devflow.ico' : 'devflow.png');
let mainWindow: BrowserWindow | null = null;
let splashWindow: BrowserWindow | null = null;
let choosingDirectory = false;
const providerConnections = new ProviderConnectionBroker({ fetch: (url, options) => net.fetch(url, options) });
const runObservations = new RunObservationBroker();
const runControls = new RunControlIpc(ipcMain, validObservationSender);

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
  window.setMenu(null);
  restrictNavigation(window.webContents);
  window.webContents.on('did-start-navigation', (_event, _url, isInPlace, isMainFrame) => {
    if (isMainFrame && !isInPlace) { providerConnections.cancel(); runControls.resetRenderer(); runObservations.resetRenderer(); }
  });
  window.webContents.on('render-process-gone', () => { providerConnections.cancel(); runControls.resetRenderer(); runObservations.resetRenderer(); });
  window.on('closed', () => { providerConnections.cancel(); runControls.resetRenderer(); runObservations.resetRenderer(); mainWindow = null; if (splashWindow && !splashWindow.isDestroyed()) splashWindow.close(); });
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
  if (choosingDirectory) return null;
  choosingDirectory = true;
  try {
    const result = await dialog.showOpenDialog(owner, { properties: ['openDirectory'] });
    if (result.canceled || owner.isDestroyed()) return null;
    if (result.filePaths.length !== 1 || !isAbsolute(result.filePaths[0]!)) throw new Error('Invalid directory selection');
    const path = await realpath(result.filePaths[0]!);
    if (!(await stat(path)).isDirectory()) throw new Error('Selected path is not a directory');
    return { path, name: basename(path) || path };
  } catch { throw new Error('DIRECTORY_SELECTION_FAILED'); }
  finally { choosingDirectory = false; }
});

function validateProviderSender(event: IpcMainInvokeEvent) {
  if (!mainWindow || mainWindow.isDestroyed() || event.sender !== mainWindow.webContents
    || event.senderFrame !== mainWindow.webContents.mainFrame || !isRendererPage(event.senderFrame.url, entryURL)) {
    throw new Error('PROVIDER_CONNECTION_FAILED');
  }
}

async function confirmProviderBinding(owner: BrowserWindow, details: ProviderBindingDetails): Promise<boolean> {
  const chinese = app.getLocale().toLowerCase().startsWith('zh');
  const result = await dialog.showMessageBox(owner, {
    type: 'question',
    title: 'DevFlow',
    message: chinese ? '允许将此凭据发送到下面的地址一次吗？' : 'Send this credential to the address below once?',
    detail: `${details.protocol}\nGET ${details.endpoint}\n\n${chinese ? '凭据环境变量' : 'Credential environment variable'}: ${details.credentialEnv}`,
    buttons: chinese ? ['取消', '允许一次'] : ['Cancel', 'Allow once'],
    defaultId: 0, cancelId: 0, noLink: true,
  });
  return !owner.isDestroyed() && owner === mainWindow && result.response === 1;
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
  providerConnections.cancel();
});

function validObservationSender(event: Pick<IpcMainInvokeEvent, 'sender' | 'senderFrame'>): boolean {
  return Boolean(mainWindow && !mainWindow.isDestroyed() && event.sender === mainWindow.webContents
    && event.senderFrame === mainWindow.webContents.mainFrame && isRendererPage(event.senderFrame.url, entryURL));
}

ipcMain.handle('backend:observe-run', (event, ...args: unknown[]) => {
  if (!validObservationSender(event) || args.length !== 1) return { ok: false, code: 'INVALID_OBSERVATION' };
  return runObservations.observe(args[0], (update) => {
    if (!validObservationSender(event)) throw new Error('INVALID_OBSERVATION');
    event.sender.send('backend:run-state', update);
  });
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
    app.on('activate', () => { if (!mainWindow) void createMainWindow(); });
  }).catch((error: unknown) => {
    console.error('DevFlow desktop startup failed:', error);
    dialog.showErrorBox('DevFlow', 'The desktop application could not start. Rebuild the application and try again.');
    app.exit(1);
  });
}
app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });

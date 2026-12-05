import { app, BrowserWindow, dialog, ipcMain, protocol, session, type WebContents } from 'electron';
import { realpath, stat } from 'node:fs/promises';
import { basename, isAbsolute, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { isRendererPage, PRODUCTION_URL, registerRendererProtocol, rendererURL, secureSession } from './renderer.js';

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
  window.on('closed', () => { mainWindow = null; if (splashWindow && !splashWindow.isDestroyed()) splashWindow.close(); });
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

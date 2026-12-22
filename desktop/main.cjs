const { app, BrowserWindow, Tray, Menu, Notification, dialog, session, nativeImage } = require('electron');
const { spawn } = require('node:child_process');
const { randomBytes } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const isMac = process.platform === 'darwin';
const dataRoot = isMac
  ? app.getPath('appData')
  : process.env.LOCALAPPDATA || path.join(app.getPath('appData'), '..', 'Local');
const dataDir = path.resolve(process.env.SPORTMATE_DESKTOP_DATA_DIR ||
  path.join(dataRoot, 'XMU SportMate'));
const settingsPath = path.join(dataDir, 'desktop-settings.json');
const iconPath = path.join(__dirname, isMac ? 'icon.png' : 'icon.ico');
fs.mkdirSync(dataDir, { recursive: true, mode: 0o700 });
app.setPath('userData', path.join(dataDir, 'desktop-profile'));
if (process.platform === 'win32') app.setAppUserModelId('cn.sportmate.desktop');

let win, tray, child, base, token, timer;
let quitting = false, requestingQuit = false, backendExited = false;
let notificationsEnabled = true;
let seen = new Set();
const liveNotifications = new Set();
try {
  notificationsEnabled = JSON.parse(fs.readFileSync(settingsPath, 'utf8')).notifications !== false;
} catch {}

const delay = (ms) => new Promise(resolve => setTimeout(resolve, ms));

async function api(route, method = 'GET') {
  const response = await fetch(base + route, {
    method, headers: { 'X-SportMate-Desktop': token, 'X-SportMate': 'local' },
    signal: AbortSignal.timeout(8000),
  });
  if (!response.ok) throw new Error('HTTP ' + response.status);
  return response.json();
}

async function launchBackend() {
  token = randomBytes(32).toString('hex');
  const env = {
    ...process.env,
    PYTHONUTF8: '1',
    SPORTMATE_DESKTOP_TOKEN: token,
    SPORTMATE_SESSION_PATH: path.join(dataDir, 'session.bin'),
    SPORTMATE_CONFIG_PATH: path.join(dataDir, 'config.json'),
    SPORTMATE_TASKS_PATH: path.join(dataDir, 'tasks.sqlite3'),
    SPORTMATE_JOURNAL_PATH: path.join(dataDir, 'booking.sqlite3'),
  };
  const project = path.resolve(__dirname, '..');
  const executable = app.isPackaged
    ? path.join(process.resourcesPath, 'backend', isMac ? 'SportMateBackend' : 'SportMateBackend.exe')
    : process.env.SPORTMATE_BACKEND_PYTHON || (isMac ? 'python3' : 'python');
  const args = app.isPackaged ? [] : ['-m', 'desktop.backend_entry'];
  child = spawn(executable, args, {
    cwd: app.isPackaged ? dataDir : project, env,
    windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'],
  });
  let stdout = '';
  child.stdout.setEncoding('utf8');
  child.stdout.on('data', chunk => {
    if (base) return;
    stdout = (stdout + chunk).slice(-4096);
    const match = stdout.match(/SPORTMATE_PORT=(\d+)/);
    if (match) base = 'http://127.0.0.1:' + match[1];
  });
  // Consume diagnostics without retaining session or request content.
  child.stderr.resume();
  child.stdin.on('error', () => {});
  child.on('error', () => { backendExited = true; });
  child.on('exit', () => {
    backendExited = true;
    if (!quitting && !requestingQuit && win) {
      dialog.showMessageBox(win, {
        type: 'error', title: '后台服务已停止',
        message: '请重新启动厦大运动助手。若任务执行中断，请先核对学校订单。',
      });
    }
  });
  const deadline = Date.now() + 60000;
  while (Date.now() < deadline && !backendExited) {
    if (base) {
      try {
        if ((await api('/api/desktop/health')).ready) return;
      } catch {}
    }
    await delay(200);
  }
  throw new Error('本地后台服务启动失败');
}

function showWindow() {
  if (!win) return;
  if (win.isMinimized()) win.restore();
  win.show();
  win.focus();
}

function updateTray() {
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: '打开厦大运动助手', click: showWindow },
    { label: '隐藏到托盘', click: () => win.hide() },
    { type: 'separator' },
    {
      label: '系统结果通知', type: 'checkbox', checked: notificationsEnabled,
      click: item => {
        try {
          fs.writeFileSync(settingsPath, JSON.stringify({ notifications: item.checked }), 'utf8');
          notificationsEnabled = item.checked;
        } catch {
          dialog.showErrorBox('设置保存失败', '请检查本地数据目录的写入权限。');
          updateTray();
        }
      },
    },
    { label: '退出应用', click: () => app.quit() },
  ]));
}

async function checkNotices(initial = false) {
  try {
    const data = await api('/api/notifications');
    if (isMac && tray) {
      // Keep task results visible even when macOS denies notification banners.
      const badge = data.unread ? String(data.unread) : '';
      tray.setTitle(badge ? ' ' + badge : '');
      app.dock.setBadge(badge);
    }
    for (const record of [...data.records].reverse()) {
      if (!initial && !seen.has(record.id) && notificationsEnabled &&
          !win.isVisible() && Notification.isSupported()) {
        const notice = new Notification({ title: record.title, body: record.message, icon: iconPath });
        liveNotifications.add(notice);
        notice.on('click', showWindow);
        notice.on('close', () => liveNotifications.delete(notice));
        notice.on('failed', () => {
          liveNotifications.delete(notice);
          if (isMac && app.dock) app.dock.bounce('informational');
        });
        notice.show();
      }
    }
    seen = new Set(data.records.map(record => record.id));
  } catch {}
}

async function prepareQuit() {
  if (requestingQuit) return;
  requestingQuit = true;
  try {
    if (!backendExited && base) {
      const { records } = await api('/api/tasks');
      const pending = records.filter(record => ['queued', 'running'].includes(record.state));
      if (pending.some(record => record.state === 'running')) {
        showWindow();
        await dialog.showMessageBox(win, {
          type: 'info', message: '预约任务正在执行，请等待结果后退出。',
        });
        return;
      }
      if (pending.length) {
        showWindow();
        const answer = await dialog.showMessageBox(win, {
          type: 'warning', buttons: ['继续后台运行', '退出应用'], defaultId: 0, cancelId: 0,
          message: '仍有待执行预约任务。退出后后台将停止，任务可能错过执行时间。',
        });
        if (answer.response !== 1) return;
      }
      try {
        await api('/api/desktop/shutdown', 'POST');
      } catch (error) {
        if (error.message === 'HTTP 409') {
          await dialog.showMessageBox(win, { type: 'info', message: '任务刚开始执行，请等待结果后退出。' });
          return;
        }
        throw error;
      }
    }
    quitting = true;
    clearInterval(timer);
    if (child && !backendExited) {
      child.stdin.end();
      // The scheduler stops before exiting; avoid terminating an active submission.
      while (!backendExited) await delay(100);
    }
    app.quit();
  } catch {
    showWindow();
    await dialog.showMessageBox(win, {
      type: 'error', message: '暂时无法确认后台状态，请稍后再退出。',
    });
  } finally {
    requestingQuit = false;
  }
}

async function start() {
  await launchBackend();
  const browserSession = session.fromPartition('sportmate');
  browserSession.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));
  browserSession.webRequest.onBeforeSendHeaders({ urls: [base + '/*'] }, (details, callback) => {
    callback({ requestHeaders: { ...details.requestHeaders, 'X-SportMate-Desktop': token } });
  });
  win = new BrowserWindow({
    width: 1440, height: 960, minWidth: 850, minHeight: 640,
    title: '厦大运动助手', icon: iconPath, show: false,
    webPreferences: { session: browserSession, sandbox: true, contextIsolation: true, nodeIntegration: false },
  });
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  win.webContents.on('will-navigate', (event, url) => {
    if (new URL(url).origin !== base) event.preventDefault();
  });
  win.on('close', event => {
    if (!quitting) {
      event.preventDefault();
      win.hide();
    }
  });
  const trayImage = nativeImage.createFromPath(isMac ? path.join(__dirname, 'trayTemplate.png') : iconPath);
  if (isMac) trayImage.setTemplateImage(true);
  tray = new Tray(trayImage);
  tray.setToolTip('厦大运动助手 · 后台运行');
  if (!isMac) tray.on('double-click', showWindow);
  updateTray();
  await win.loadURL(base + '/');
  showWindow();
  await checkNotices(true);
  timer = setInterval(() => checkNotices(), 3000);
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', showWindow);
  app.on('activate', showWindow);
  app.on('window-all-closed', () => {});
  app.on('before-quit', event => {
    if (!quitting) {
      event.preventDefault();
      void prepareQuit();
    }
  });
  app.whenReady().then(start).catch(async () => {
    dialog.showErrorBox('厦大运动助手', '无法启动本地服务。请关闭应用后重试。');
    quitting = true;
    if (child && !backendExited) child.stdin.end();
    app.quit();
  });
}

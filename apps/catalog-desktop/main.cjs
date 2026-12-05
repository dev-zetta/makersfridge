const { app, BrowserWindow, dialog, nativeTheme, shell } = require('electron')
const { spawn } = require('node:child_process')
const { randomBytes } = require('node:crypto')
const { createInterface } = require('node:readline')
const path = require('node:path')
const fs = require('node:fs')

let backend = null
let mainWindow = null
let quitting = false
let backendError = ''
let started = false

function stateDirectory() {
  const override = process.env.MAKERSFRIDGE_DESKTOP_STATE || process.env.MAKERS_SUPPLY_DESKTOP_STATE
  if (override) return path.resolve(override)
  const base = app.getPath('appData')
  const current = path.join(base, 'makersfridge')
  if (fs.existsSync(current)) return current
  for (const name of ["Maker's Supply Catalog", 'makers-supply-catalog-desktop', 'makers-supply-catalog']) {
    const legacy = path.join(base, name)
    if (fs.existsSync(legacy)) return legacy
  }
  return current
}

app.setPath('userData', stateDirectory())

function dataDirectory() {
  const override = process.env.MAKERSFRIDGE_DESKTOP_DATA || process.env.MAKERS_SUPPLY_DESKTOP_DATA
  if (override) {
    return path.resolve(override)
  }
  if (process.platform === 'darwin') {
    return path.resolve(path.dirname(process.execPath), '../../..')
  }
  return path.dirname(process.execPath)
}

function backendExecutable() {
  const filename = process.platform === 'win32'
    ? 'makersfridge-backend.exe'
    : 'makersfridge-backend'
  return path.join(process.resourcesPath, 'backend', filename)
}

function waitForBackend(service) {
  return new Promise((resolve, reject) => {
    const lines = createInterface({ input: service.stdout })
    const timeout = setTimeout(
      () => fail(new Error('Catalog service did not become ready')),
      120_000
    )
    function cleanup() {
      clearTimeout(timeout)
      service.removeListener('error', fail)
      service.removeListener('exit', onExit)
      lines.close()
      service.stdout.resume()
    }
    function fail(error) {
      cleanup()
      reject(error)
    }
    function onExit(code, signal) {
      const reason = signal ?? `code ${code}`
      fail(new Error(`Catalog service exited with ${reason}.\n${backendError}`))
    }
    service.once('error', fail)
    service.once('exit', onExit)
    lines.on('line', line => {
      const message = /^MAKERSFRIDGE_BACKEND_PORT ([1-9]\d{0,4})$/.exec(line)
      if (!message) return
      const port = Number(message[1])
      if (port > 65_535) {
        fail(new Error('Catalog service returned an invalid port'))
        return
      }
      cleanup()
      resolve(new URL(`http://127.0.0.1:${port}`).origin)
    })
  })
}

function authenticateLocalRequests(window, localOrigin, token) {
  const { webContents } = window
  const credential = `Bearer ${token}`
  webContents.session.webRequest.onBeforeSendHeaders((details, callback) => {
    const headers = details.requestHeaders
    const local = details.webContentsId === webContents.id
      && new URL(details.url).origin === localOrigin
    for (const [name, value] of Object.entries(headers)) {
      if (name.toLowerCase() === 'authorization' && (local || value === credential)) {
        delete headers[name]
      }
    }
    if (local) headers.Authorization = credential
    callback({ requestHeaders: headers })
  })
}

function openExternalLinks(window, localOrigin) {
  window.webContents.setWindowOpenHandler(({ url }) => {
    const target = new URL(url)
    if (target.origin !== localOrigin && ['http:', 'https:'].includes(target.protocol)) {
      void shell.openExternal(url)
    }
    return { action: 'deny' }
  })
  function handleNavigation(event) {
    const target = new URL(event.url)
    if (target.origin !== localOrigin) {
      event.preventDefault()
      if (['http:', 'https:'].includes(target.protocol)) void shell.openExternal(target.href)
    }
  }
  window.webContents.on('will-navigate', handleNavigation)
  window.webContents.on('will-redirect', handleNavigation)
}

async function loadInitialPage(window, url) {
  try {
    await window.loadURL(url)
  } catch (error) {
    // The window can be used before every initial resource finishes loading.
    // A local link can therefore cancel this first navigation without a startup failure.
    if (error?.code !== 'ERR_ABORTED' || window.isDestroyed()) throw error
  }
}

async function startApplication() {
  const accessToken = randomBytes(32).toString('hex')
  backend = spawn(
    backendExecutable(),
    [
      '--port', '0',
      '--auth-stdin',
      '--data-dir', dataDirectory(),
      '--state-dir', app.getPath('userData')
    ],
    { stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true }
  )
  backend.stdout.on('data', chunk => console.log(`[catalog] ${chunk.toString().trimEnd()}`))
  backend.stderr.on('data', chunk => {
    backendError = (backendError + chunk.toString()).slice(-8192)
    console.error(`[catalog] ${chunk.toString().trimEnd()}`)
  })
  backend.once('exit', code => {
    if (!quitting && started) {
      dialog.showErrorBox('Maker\'s Fridge stopped', `The local service exited (${code}).`)
      app.quit()
    }
  })
  const ready = waitForBackend(backend)
  backend.stdin.on('error', error => console.error(`[catalog startup] ${error.message}`))
  backend.stdin.end(`${accessToken}\n`)
  const url = await ready
  if (quitting) return

  mainWindow = new BrowserWindow({
    width: 1440,
    height: 920,
    minWidth: 960,
    minHeight: 640,
    show: false,
    autoHideMenuBar: true,
    backgroundColor: nativeTheme.shouldUseDarkColors ? '#111923' : '#f5f6f7',
    title: "Maker's Fridge",
    icon: path.join(process.resourcesPath, 'makersfridge-logo.png'),
    webPreferences: {
      contextIsolation: true,
      devTools: false,
      nodeIntegration: false,
      sandbox: true
    }
  })
  authenticateLocalRequests(mainWindow, url, accessToken)
  openExternalLinks(mainWindow, url)
  mainWindow.once('ready-to-show', () => mainWindow.show())
  mainWindow.once('closed', () => {
    mainWindow = null
    app.quit()
  })
  await loadInitialPage(mainWindow, url)
  started = true
}

const singleInstance = app.requestSingleInstanceLock()
if (!singleInstance) {
  app.quit()
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore()
      mainWindow.focus()
    }
  })
  app.whenReady().then(startApplication).catch(error => {
    console.error('[catalog startup]', error)
    if (!quitting) dialog.showErrorBox("Maker's Fridge could not start", String(error))
    app.quit()
  })
}

app.on('before-quit', event => {
  const service = backend
  if (!service?.pid || service.exitCode !== null || service.signalCode !== null) {
    quitting = true
    return
  }
  event.preventDefault()
  if (quitting) return
  quitting = true
  // Keep the desktop process alive until its service has released the port.
  const deadline = setTimeout(() => service.kill('SIGKILL'), 5_000)
  service.once('exit', () => {
    clearTimeout(deadline)
    app.quit()
  })
  service.kill()
})

app.on('window-all-closed', () => app.quit())

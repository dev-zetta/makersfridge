const assert = require('node:assert/strict')
const { execFileSync } = require('node:child_process')
const { EventEmitter } = require('node:events')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { PassThrough } = require('node:stream')
const test = require('node:test')
const vm = require('node:vm')

test('Windows installer scratch directories are cleaned up on exit', () => {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'catalog-installer-'))
  try {
    execFileSync(process.execPath, ['-e', `
      const { writeFileSync } = require('node:fs')
      const { createRequire } = require('node:module')
      const { join } = require('node:path')
      const { promisify } = require('node:util')
      const installerRequire = createRequire(require.resolve('electron-winstaller/package.json'))
      const temp = installerRequire('temp')
      temp.track()
      promisify(temp.mkdir)('si-').then(directory => writeFileSync(join(directory, 'file'), 'test'))
    `], {
      cwd: path.join(__dirname, '..'),
      env: { ...process.env, TMPDIR: scratch, TMP: scratch, TEMP: scratch }
    })
    assert.deepEqual(fs.readdirSync(scratch), [])
  } finally {
    fs.rmSync(scratch, { recursive: true, force: true })
  }
})

const source = fs.readFileSync(path.join(__dirname, '../main.cjs'), 'utf8')
const { authenticateLocalRequests, loadInitialPage, waitForBackend } = vm.runInNewContext(
  source + '\n;({ authenticateLocalRequests, loadInitialPage, waitForBackend })', {
    require: name => name === 'electron'
      ? { app: {
          getPath: () => '/tmp/makersfridge-startup-test', setPath() {},
          requestSingleInstanceLock: () => false, quit() {}, on() {}
        } }
      : require(name),
    process: { env: {} },
    console, URL, setTimeout, clearTimeout
  }
)

test('only the sidecar startup message establishes its local origin', async () => {
  const service = new EventEmitter()
  service.stdout = new PassThrough()
  const ready = waitForBackend(service)
  service.stdout.write('startup log\nMAKERSFRIDGE_BACKEND_PORT 31')
  service.stdout.end('337\n')
  assert.equal(await ready, 'http://127.0.0.1:31337')
})

test('startup reports a rejected sidecar before any port was announced', async () => {
  const service = new EventEmitter()
  service.stdout = new PassThrough()
  const ready = waitForBackend(service)
  service.emit('exit', 42, null)
  await assert.rejects(ready, /Catalog service exited with code 42/)
  service.stdout.end()
})

test('desktop credentials stay bound to the app window and exact sidecar origin', () => {
  let handler
  const window = {
    webContents: {
      id: 1,
      session: { webRequest: { onBeforeSendHeaders(callback) { handler = callback } } }
    }
  }
  const origin = 'http://127.0.0.1:8080'
  const token = 'a'.repeat(64)
  authenticateLocalRequests(window, origin, token)
  function request(url, webContentsId, requestHeaders = {}) {
    return new Promise(resolve => handler({ url, webContentsId, requestHeaders }, resolve))
  }
  return Promise.all([
    request(`${origin}/static/styles.css`, 1, { authorization: 'replace me' }),
    request(`${origin}/`, 2),
    request('http://127.0.0.1:8081/', 1, { Authorization: `Bearer ${token}` })
  ]).then(([catalog, otherWindow, otherOrigin]) => {
    assert.deepEqual(catalog.requestHeaders, { Authorization: `Bearer ${token}` })
    assert.deepEqual(otherWindow.requestHeaders, {})
    assert.deepEqual(otherOrigin.requestHeaders, {})
  })
})

test('early navigation can cancel the initial load without a fatal startup error', async () => {
  const error = Object.assign(new Error('navigation superseded'), { code: 'ERR_ABORTED' })
  await loadInitialPage({
    loadURL: () => Promise.reject(error),
    isDestroyed: () => false
  }, 'http://127.0.0.1:8000/')
})

test('genuine initial page failures remain fatal', async () => {
  const error = Object.assign(new Error('service unavailable'), { code: 'ERR_CONNECTION_REFUSED' })
  await assert.rejects(loadInitialPage({
    loadURL: () => Promise.reject(error),
    isDestroyed: () => false
  }, 'http://127.0.0.1:8000/'), candidate => candidate === error)
})

test('an aborted load in a destroyed window is reported to the shutdown handler', async () => {
  const error = Object.assign(new Error('window closed'), { code: 'ERR_ABORTED' })
  await assert.rejects(loadInitialPage({
    loadURL: () => Promise.reject(error),
    isDestroyed: () => true
  }, 'http://127.0.0.1:8000/'), candidate => candidate === error)
})

test('renamed desktop app reuses its old profile and honors explicit overrides', () => {
  const existing = new Set([path.join('/profiles', "Maker's Supply Catalog")])
  const env = {}
  let selected
  const choose = vm.runInNewContext(source + '\nstateDirectory', {
    require: name => {
      if (name === 'electron') return { app: {
        getPath: () => '/profiles', setPath: (_, value) => { selected = value },
        requestSingleInstanceLock: () => false, quit() {}, on() {}
      } }
      if (name === 'node:fs') return { existsSync: value => existing.has(value) }
      return require(name)
    },
    process: { env }, console
  })
  assert.equal(selected, path.join('/profiles', "Maker's Supply Catalog"))
  existing.add(path.join('/profiles', 'makersfridge'))
  assert.equal(choose(), path.join('/profiles', 'makersfridge'))
  env.MAKERS_SUPPLY_DESKTOP_STATE = '/legacy-override'
  assert.equal(choose(), path.resolve('/legacy-override'))
  env.MAKERSFRIDGE_DESKTOP_STATE = '/new-override'
  assert.equal(choose(), path.resolve('/new-override'))
})

function shutdownFixture() {
  const app = new EventEmitter()
  const service = new EventEmitter()
  const signals = []
  const timers = new Set()
  Object.assign(service, {
    pid: 42, exitCode: null, signalCode: null,
    kill(signal = 'SIGTERM') { signals.push(signal); return true }
  })
  let exits = 0
  Object.assign(app, {
    getPath: () => '/tmp/makersfridge-shutdown-test',
    setPath() {}, requestSingleInstanceLock: () => false,
    quit() {
      let waiting = false
      app.emit('before-quit', { preventDefault() { waiting = true } })
      if (!waiting) exits++
    }
  })
  vm.runInNewContext(source + '\nbackend = service;', {
    require: name => name === 'electron' ? { app } : require(name),
    process: { env: {} }, console, service,
    setTimeout(callback) { timers.add(callback); return callback },
    clearTimeout(callback) { timers.delete(callback) }
  })
  // The failed instance-lock path calls quit before the test service is attached.
  exits = 0
  return { app, service, signals, timers, exits: () => exits }
}

test('quit waits for the catalog service and handles repeat close requests', () => {
  const { app, service, signals, timers, exits } = shutdownFixture()
  app.quit()
  app.quit()
  assert.equal(exits(), 0)
  assert.deepEqual(signals, ['SIGTERM'])
  service.exitCode = 0
  service.emit('exit', 0)
  assert.equal(exits(), 1)
  assert.equal(timers.size, 0)
})

test('quit force-stops a catalog service that exceeds the grace period', () => {
  const { app, service, signals, timers, exits } = shutdownFixture()
  app.quit()
  const [expire] = timers
  assert.ok(expire)
  expire()
  assert.deepEqual(signals, ['SIGTERM', 'SIGKILL'])
  assert.equal(exits(), 0)
  service.signalCode = 'SIGKILL'
  service.emit('exit', null, 'SIGKILL')
  assert.equal(exits(), 1)
})

const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')

// electron-winstaller uses temp.track() and temp.mkdir(prefix, callback).
const directories = new Set()
let tracking = false

function track() {
  if (!tracking) {
    tracking = true
    process.once('exit', () => {
      for (const directory of directories) {
        try {
          fs.rmSync(directory, { recursive: true, force: true, maxRetries: 6 })
        } catch (error) {
          console.warn('Could not remove the Windows installer temporary directory:', error.message)
        }
      }
    })
  }
  return module.exports
}

function mkdir(prefix, callback) {
  if (typeof prefix !== 'string' || !prefix || path.basename(prefix) !== prefix) {
    process.nextTick(callback, new TypeError('Expected a temporary directory name prefix'))
    return
  }
  fs.mkdtemp(path.join(os.tmpdir(), prefix), (error, directory) => {
    if (!error && tracking) directories.add(directory)
    callback(error, directory)
  })
}

module.exports = { mkdir, track }

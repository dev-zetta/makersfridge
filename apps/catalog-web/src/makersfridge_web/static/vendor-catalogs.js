const settings = document.querySelector("[data-catalog-settings]")
const csrf = settings.querySelector('input[name="csrf"]').value
const message = settings.querySelector("[data-catalog-message]")
const errorBanner = settings.querySelector("[data-catalog-error]")
const refreshButton = settings.querySelector("[data-refresh-catalogs]")
const installedSection = settings.querySelector("[data-installed-section]")
const installedList = settings.querySelector("[data-installed-catalogs]")
const installForm = settings.querySelector("[data-vendor-install-form]")
const availableList = settings.querySelector("[data-available-catalogs]")
const installButton = settings.querySelector("[data-install-catalogs]")
const downloadTotal = settings.querySelector("[data-selected-download]")
const selected = new Set()
const sending = new Set()
const formatNumber = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 })

let state = { available: [], installed: [], jobs: {}, checking: false }
let refreshPending = false
let requestError = ""
let rowsKey = ""
let completion = ""
let hadActiveDownloads = false
let timer
let requestNumber = 0

function sizeLabel(bytes) {
  const [size, unit] = bytes >= 1024 ** 3 ? [bytes / 1024 ** 3, "GiB"]
    : bytes >= 1024 ** 2 ? [bytes / 1024 ** 2, "MiB"] : [bytes / 1024, "KiB"]
  return `${formatNumber.format(size)} ${unit}`
}

function productCount(count) {
  return `${formatNumber.format(count)} ${count === 1 ? "product" : "products"}`
}

function setText(element, text) {
  if (element.textContent !== text) element.textContent = text
}

function append(parent, tag, text = "", className = "") {
  const element = document.createElement(tag)
  element.textContent = text
  if (className) element.className = className
  parent.append(element)
  return element
}

function addButton(container, vendor, action, label, callback) {
  const button = append(container, "button", label, "secondary-button")
  button.type = "button"
  button.dataset.vendorId = vendor.id
  button.dataset.action = action
  button.setAttribute("aria-label", `${label} for ${vendor.name}`)
  button.disabled = sending.has(vendor.id)
  button.addEventListener("click", callback)
}

function jobText(job) {
  if (job?.state === "queued") return "Waiting to download…"
  if (job?.state === "downloading") return job.offline ? "Downloading offline files…" : "Downloading catalog…"
  if (job?.state === "failed") return job.error || "Download failed."
  return ""
}

function showChangelog(container, vendor) {
  if (!vendor?.changelog?.length) return
  const details = append(container, "details", "", "vendor-catalog-changelog")
  append(details, "summary", "Changelog")
  const entries = append(details, "ol")
  for (const change of vendor.changelog) {
    const entry = append(entries, "li")
    append(entry, "strong", `Version ${change.version}`)
    append(entry, "p", change.summary)
  }
}

function drawInstalled(vendor, available, job) {
  const row = document.createElement("li")
  const info = append(row, "div")
  append(info, "h3", vendor.name)
  const details = [productCount(vendor.product_count)]
  if (vendor.version) details.push(`Version ${vendor.version}`)
  else if (!vendor.content_id) details.push("Bundled")
  if (vendor.hidden) details.push("Hidden from browsing")
  if (vendor.content_id && vendor.offline) details.push("Offline files downloaded")
  append(info, "p", details.join(" · "), "muted")
  showChangelog(info, available)
  if (job) append(info, "p", jobText(job), job.state === "failed" ? "error" : "muted").dataset.vendorState = ""

  const actions = append(row, "div", "", "vendor-catalog-actions")
  const hasUpdate = available && vendor.content_id !== available.content_id
  if (!job || job.state === "failed") {
    if (available && job?.state === "failed") {
      addButton(actions, vendor, "retry", "Retry download", () => submitInstall([vendor.id], job.offline))
    } else if (hasUpdate) {
      addButton(actions, vendor, "update", `Update · ${sizeLabel(available.metadata_size)}`, () => submitInstall([vendor.id]))
    }
    if (available?.offline_size && (hasUpdate || !vendor.offline) && !job) {
      const size = available.offline_size + (hasUpdate ? available.metadata_size : 0)
      const label = hasUpdate ? "Update with offline files" : "Download offline files"
      addButton(actions, vendor, "offline", `${label} · ${sizeLabel(size)}`, () => submitInstall([vendor.id], true))
    }
  }
  addButton(actions, vendor, "visibility", vendor.hidden ? "Show in catalog" : "Hide from catalog", () => {
    mutate([vendor.id], "/settings/catalogs/visibility", {
      vendor_id: vendor.id, hidden: String(!vendor.hidden),
    })
  })
  return row
}

function drawAvailable(vendor, job) {
  const row = document.createElement("li")
  const info = append(row, "div")
  const label = append(info, "label", "", "checkbox-label")
  const check = append(label, "input")
  check.type = "checkbox"
  check.value = vendor.id
  check.dataset.vendorId = vendor.id
  check.dataset.action = "select"
  check.checked = selected.has(vendor.id)
  check.disabled = sending.has(vendor.id) || Boolean(job && job.state !== "failed")
  check.addEventListener("change", () => {
    if (check.checked) selected.add(vendor.id)
    else selected.delete(vendor.id)
    updateSelection()
  })
  const details = append(label, "span")
  append(details, "strong", vendor.name)
  const version = vendor.version ? `Version ${vendor.version} · ` : ""
  append(details, "small", `${version}${productCount(vendor.product_count)} · ${sizeLabel(vendor.metadata_size)}`)
  showChangelog(info, vendor)
  if (job) append(info, "p", jobText(job), job.state === "failed" ? "error" : "muted").dataset.vendorState = ""
  if (job?.state === "failed") {
    addButton(row, vendor, "retry", "Retry download", () => submitInstall([vendor.id], job.offline))
  }
  return row
}

function selectedVendors() {
  return state.available.filter(vendor => {
    const job = state.jobs[vendor.id]
    return selected.has(vendor.id) && !sending.has(vendor.id) && (!job || job.state === "failed")
  })
}

function updateSelection() {
  const vendors = selectedVendors()
  installButton.disabled = vendors.length === 0
  setText(downloadTotal, vendors.length
    ? `${vendors.length} selected · ${sizeLabel(vendors.reduce((total, vendor) => total + vendor.metadata_size, 0))}`
    : "")
}

function render() {
  const { available, installed, jobs, checking, registry_error: registryError } = state
  const activeDownloads = Object.values(jobs).filter(job => job.state !== "failed").length
  const busy = refreshPending || checking
  refreshButton.hidden = false
  refreshButton.disabled = busy
  const alert = requestError || registryError || ""
  errorBanner.hidden = !alert
  setText(errorBanner, alert)
  if (hadActiveDownloads && !activeDownloads) {
    completion = Object.values(jobs).some(job => job.state === "failed")
      ? "A catalog download failed. Select Retry download to try again."
      : "Catalog downloads complete."
  }
  hadActiveDownloads = activeDownloads > 0
  let summary = completion
  if (activeDownloads) {
    summary = activeDownloads === 1
      ? "1 download in progress. You can browse while it finishes."
      : `${activeDownloads} downloads in progress. You can browse while they finish.`
  } else if (busy) summary = "Checking for vendor catalogs…"
  setText(message, summary)

  const key = JSON.stringify([available, installed, jobs, [...sending]])
  if (rowsKey === key) return
  rowsKey = key
  const focus = document.activeElement?.dataset
  const choices = new Map(available.map(vendor => [vendor.id, vendor]))
  const installedIds = new Set(installed.map(vendor => vendor.id))
  const remaining = available.filter(vendor => !installedIds.has(vendor.id))
  const remainingIds = new Set(remaining.map(vendor => vendor.id))
  for (const id of selected) if (!remainingIds.has(id)) selected.delete(id)
  const byName = (left, right) => left.name.localeCompare(right.name)
  installedList.replaceChildren(...[...installed].sort(byName).map(vendor => {
    return drawInstalled(vendor, choices.get(vendor.id), jobs[vendor.id])
  }))
  availableList.replaceChildren(...remaining.sort(byName).map(vendor => drawAvailable(vendor, jobs[vendor.id])))
  installedSection.hidden = !installed.length
  installForm.hidden = !remaining.length
  updateSelection()
  if (focus?.vendorId && focus.action) {
    settings.querySelector(
      `[data-vendor-id="${CSS.escape(focus.vendorId)}"][data-action="${CSS.escape(focus.action)}"]`,
    )?.focus()
  }
}

async function post(path, fields = {}) {
  const body = new URLSearchParams({ csrf })
  for (const [name, values] of Object.entries(fields)) {
    for (const value of Array.isArray(values) ? values : [values]) body.append(name, value)
  }
  const response = await fetch(path, { method: "POST", body })
  if (response.ok) return
  const payload = await response.json().catch(() => null)
  throw new Error(typeof payload?.detail === "string" ? payload.detail : "The catalog request failed. Try again.")
}

async function loadStatus() {
  const number = ++requestNumber
  window.clearTimeout(timer)
  try {
    const response = await fetch("/settings/catalogs/status")
    if (!response.ok) throw new Error("Could not read the catalog settings. Try again.")
    const status = await response.json()
    if (number !== requestNumber) return
    state = status
  } catch (error) {
    if (number !== requestNumber) return
    requestError = error.message
  }
  render()
  if (state.checking || Object.values(state.jobs).some(job => job.state !== "failed")) {
    timer = window.setTimeout(loadStatus, 1250)
  }
}

async function refreshRegistry() {
  requestError = ""
  refreshPending = true
  render()
  try {
    await post("/settings/catalogs/refresh")
  } catch (error) {
    requestError = error.message
  } finally {
    refreshPending = false
    await loadStatus()
  }
}

async function mutate(ids, path, body) {
  for (const id of ids) sending.add(id)
  requestError = ""
  render()
  try {
    await post(path, body)
    return true
  } catch (error) {
    requestError = error.message
    return false
  } finally {
    for (const id of ids) sending.delete(id)
    await loadStatus()
  }
}

async function submitInstall(ids, offline = false) {
  const accepted = await mutate(ids, "/settings/catalogs/install", {
    vendor_ids: ids, offline: String(offline),
  })
  if (!accepted) return
  for (const id of ids) selected.delete(id)
  if (settings.dataset.setup === "true") {
    settings.dataset.setup = "false"
    settings.querySelector("[data-skip-catalog-setup]").hidden = true
    settings.querySelector("[data-complete-catalog-setup]").hidden = false
  }
  updateSelection()
}

installForm.addEventListener("submit", event => {
  event.preventDefault()
  const chosen = selectedVendors()
  if (chosen.length) submitInstall(chosen.map(vendor => vendor.id))
})
refreshButton.addEventListener("click", refreshRegistry)
await loadStatus()
refreshRegistry()

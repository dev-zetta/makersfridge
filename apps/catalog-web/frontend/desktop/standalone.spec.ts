import {
  _electron as electron, expect, test, type ElectronApplication, type Locator, type Page,
} from "@playwright/test";
import { copyFile, mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { spawnSync, type ChildProcess } from "node:child_process";
import { crc32 } from "node:zlib";

type DownloadState = { filename: string; state: string } | null;
type DownloadGlobal = { catalogDownload: DownloadState };
type NativeDownload = {
  setSavePath(path: string): void;
  getFilename(): string;
  once(event: "done", callback: (event: unknown, state: string) => void): void;
};

const customCatalogName = "Desktop workshop";
const customProductName = "Workshop motor bracket";

function customCatalogFixture(): Buffer {
  const entries = {
    "manifest.json": { schema_version: 1, id: "desktop-workshop", name: customCatalogName },
    "products/desktop-bracket.json": {
      id: "desktop-bracket",
      name: customProductName,
      part_numbers: ["LA024"],
      first_seen: "2026-01-01T00:00:00Z",
      last_seen: "2026-01-01T00:00:00Z",
    },
  };
  // Store two entries without compression. The app validates both headers and CRCs.
  const files: Buffer[] = [];
  const directory: Buffer[] = [];
  let fileOffset = 0;
  for (const [filename, value] of Object.entries(entries)) {
    const name = Buffer.from(filename);
    const data = Buffer.from(JSON.stringify(value));
    const checksum = crc32(data);
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt32LE(checksum, 14);
    local.writeUInt32LE(data.length, 18);
    local.writeUInt32LE(data.length, 22);
    local.writeUInt16LE(name.length, 26);
    files.push(local, name, data);

    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50, 0);
    central.writeUInt16LE(20, 4);
    central.writeUInt16LE(20, 6);
    central.writeUInt32LE(checksum, 16);
    central.writeUInt32LE(data.length, 20);
    central.writeUInt32LE(data.length, 24);
    central.writeUInt16LE(name.length, 28);
    central.writeUInt32LE(fileOffset, 42);
    directory.push(central, name);
    fileOffset += local.length + name.length + data.length;
  }
  const index = Buffer.concat(directory);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(Object.keys(entries).length, 8);
  end.writeUInt16LE(Object.keys(entries).length, 10);
  end.writeUInt32LE(index.length, 12);
  end.writeUInt32LE(fileOffset, 16);
  return Buffer.concat([...files, index, end]);
}

async function expectStockAndCustomSearch(page: Page): Promise<void> {
  await page.getByRole("searchbox").fill("LA024");
  await page.getByRole("button", { name: "Apply filters" }).click();
  await expect(page.getByRole("heading", { name: customProductName, exact: true })).toBeVisible();
  await expect(
    page.locator('.product-card a[href^="/products/la024-030-micro-dc-motor-with-sh1-0?"]'),
  ).toBeVisible();
}

async function saveDownload(
  app: ElectronApplication, destination: string, filename: string, link: Locator,
): Promise<Buffer> {
  await app.evaluate(({ session }, destination) => {
    const status = globalThis as unknown as DownloadGlobal;
    status.catalogDownload = null;
    session.defaultSession.once("will-download", (_event: unknown, item: NativeDownload) => {
      item.setSavePath(destination);
      item.once("done", (_event, state) => {
        status.catalogDownload = { filename: item.getFilename(), state };
      });
    });
  }, destination);
  await link.click();
  await expect.poll(() => app.evaluate(() => (
    globalThis as unknown as DownloadGlobal
  ).catalogDownload)).toEqual({ filename, state: "completed" });
  return readFile(destination);
}

async function cleanup(app: ElectronApplication | undefined, child: ChildProcess | undefined): Promise<void> {
  if (!app || !child || child.exitCode !== null) return;
  await Promise.race([app.close().catch(() => {}),
    new Promise<void>((resolve) => setTimeout(resolve, 5_000))]);
  if (child.exitCode === null) {
    if (process.platform === "win32" && child.pid) {
      spawnSync("taskkill", ["/PID", String(child.pid), "/T", "/F"]);
    } else child.kill("SIGKILL");
  }
}

test("delivered offline app preserves lists, CAD and catalogs, previews models, exports, and stops its sidecar", async () => {
  const executablePath = process.env.E2E_DESKTOP_EXECUTABLE;
  if (!executablePath) throw new Error("E2E_DESKTOP_EXECUTABLE must identify the extracted app");
  const state = await mkdtemp(path.join(tmpdir(), "catalog-state-Ž-"));
  const importedName = "Imported triangle";
  const importedFilename = "triangle.stl";
  const importedBytes = Buffer.from(
    "solid triangle\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\n"
    + "vertex 0 1 0\nendloop\nendfacet\nendsolid triangle\n",
  );
  let application: ElectronApplication | undefined;
  let child: ChildProcess | undefined;
  const launch = async () => {
    const app = await electron.launch({
      executablePath,
      chromiumSandbox: true,
      args: process.env.E2E_DESKTOP_SOFTWARE_GPU === "1"
        ? ["--use-gl=angle", "--use-angle=swiftshader"] : [],
      env: { ...process.env, MAKERSFRIDGE_DESKTOP_STATE: state },
      timeout: 60_000,
    });
    application = app;
    child = app.process();
    app.on("console", (message) => console.log(`[electron] ${message.text()}`));
    child.stdout?.on("data", (chunk) => process.stdout.write(chunk));
    child.stderr?.on("data", (chunk) => process.stderr.write(chunk));
    // Exercise navigation while the initial deferred bundle is still loading.
    await app.evaluate(({ session }) => {
      let delayed = false;
      session.defaultSession.webRequest.onBeforeRequest((
        details: { url: string }, callback: (response: { cancel?: boolean }) => void,
      ) => {
        if (!delayed && new URL(details.url).pathname === "/static/viewer.js") {
          delayed = true;
          setTimeout(() => callback({}), 2_000);
        } else callback({});
      });
    });
    console.log("Electron launched; waiting for catalog window");
    // The installed catalog is fully hashed before the window opens.
    const page = await app.firstWindow({ timeout: 120_000 });
    await page.context().route("**/*", (route) => {
      const url = new URL(route.request().url());
      if (url.hostname === "127.0.0.1" || ["data:", "blob:"].includes(url.protocol)) {
        return route.continue();
      }
      return route.abort();
    });
    await expect(page.getByRole("heading", { name: "Hardware catalog" })).toBeVisible();
    await expect(page).toHaveTitle("Maker's Fridge");
    const security = await app.evaluate(({ app, BrowserWindow }) => {
      const preferences = BrowserWindow.getAllWindows()[0].webContents.getLastWebPreferences();
      return {
        sandbox: preferences.sandbox,
        contextIsolation: preferences.contextIsolation,
        nodeIntegration: preferences.nodeIntegration,
        noSandbox: app.commandLine.hasSwitch("no-sandbox"),
        unsafeSoftware: app.commandLine.hasSwitch("enable-unsafe-swiftshader"),
        noGpuSandbox: app.commandLine.hasSwitch("disable-gpu-sandbox"),
      };
    });
    expect(security).toEqual({ sandbox: true, contextIsolation: true,
      nodeIntegration: false, noSandbox: false, unsafeSoftware: false, noGpuSandbox: false });
    return { app, page };
  };
  try {
    let launched = await launch();
    application = launched.app;
    let page = launched.page;
    const origin = new URL(page.url()).origin;
    expect((await fetch(`${origin}/healthz`)).status).toBe(401);
    expect((await fetch(`${origin}/lists`)).status).toBe(401);
    await page.getByRole("searchbox").fill("motor");
    await page.getByRole("button", { name: "Apply filters" }).click();
    await expect(page.locator(".product-card").first()).toBeVisible();
    for (const [product, selector] of [
      ["la024-030-micro-dc-motor-with-sh1-0", ".preview-button[data-model-name$='.stl']"],
      ["aa004-bt2-6-socket-head-cap-self-tapping-screw-shcs", ".preview-button[data-model-name$='.3mf']"],
    ]) {
      console.log(`Previewing ${product}`);
      await page.goto(`${origin}/products/${product}`);
      await page.locator(selector).first().click();
      await expect(page.locator("#model-viewer")).toHaveAttribute("aria-busy", "false");
      await expect(page.locator("#model-viewer canvas")).toBeVisible();
      await page.locator("#model-dialog").screenshot({
        path: `test-results/desktop/${product}-preview.png`,
      });
      await page.locator("#model-dialog .dialog-close").click();
    }
    await page.goto(`${origin}/lists`);
    await page.getByLabel("Name", { exact: true }).fill("Žluťoučký 🔩");
    await page.getByRole("button", { name: "Create list" }).click();
    const listPath = new URL(page.url()).pathname;
    await page.getByRole("link", { name: "Browse and select products" }).click();
    await page.getByRole("searchbox").fill("LA024");
    await page.getByRole("button", { name: "Apply filters" }).click();
    await expect(page.locator(".product-card").first()).toBeVisible();
    await page.locator("[data-product-select]").first().check();
    await page.getByRole("button", { name: /Selected 1/ }).click();
    await page.getByRole("combobox", { name: "Price source", exact: true }).selectOption("eu");
    await page.getByRole("button", { name: "Add selected products" }).click();
    await expect(page.locator(".line-item")).toHaveCount(1);
    await page.getByLabel("Build status").selectOption("in_progress");
    await page.getByLabel("Build notes").fill("Verify the printed enclosure before assembly.");
    await page.getByRole("button", { name: "Save build", exact: true }).click();
    await page.getByLabel("New build step").fill("Print enclosure");
    await page.getByRole("button", { name: "Add step", exact: true }).click();
    await page.getByRole("button", { name: "Mark done: Print enclosure" }).click();
    await page.getByLabel(/Completed quantity for/).fill("1");
    await page.getByRole("button", { name: "Save progress", exact: true }).click();
    for (const format of ["CSV", "JSON", "ZIP"]) {
      console.log(`Downloading ${format}`);
      const destination = path.join(state, `export.${format.toLowerCase()}`);
      const link = format === "ZIP"
        ? page.getByRole("button", { name: "Export project ZIP", exact: true })
        : page.getByRole("link", { name: `Export ${format}` });
      const content = await saveDownload(
        application, destination, `Žluťoučký 🔩.${format.toLowerCase()}`, link,
      );
      expect(content.length).toBeGreaterThan(0);
      if (format === "JSON") {
        const exported = JSON.parse(content.toString());
        expect(exported.build.status).toBe("in_progress");
        expect(exported.build.completed_steps).toBe(1);
        expect(exported.items[0].completed_quantity).toBe(1);
      } else if (format === "ZIP") {
        expect(content.subarray(0, 4).equals(Buffer.from("PK\x03\x04"))).toBe(true);
        await copyFile(destination, "test-results/desktop/project-export.zip");
      }
    }
    await page.getByRole("link", { name: "Create project from this list" }).click();
    await page.getByLabel("Name", { exact: true }).fill("Enclosure upgrade");
    await page.getByLabel("Description").fill("Reuse the saved hardware and checklist.");
    await page.getByRole("button", { name: "Create project" }).click();
    const projectPath = new URL(page.url()).pathname;
    await expect(page.getByRole("heading", { name: "Enclosure upgrade" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Reopen: Print enclosure" })).toBeVisible();
    await page.goto(origin);
    await page.route("**/settings/catalogs/refresh", (route) => route.fulfill({
      status: 202, json: { checking: false },
    }), { times: 1 });
    await page.getByRole("link", { name: "Catalog settings", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Catalog settings", exact: true })).toBeVisible();
    await page.getByRole("link", { name: "Import a custom catalog", exact: true }).click();
    await page.getByLabel("Catalog ZIP", { exact: true }).setInputFiles({
      name: "desktop-workshop.zip", mimeType: "application/zip", buffer: customCatalogFixture(),
    });
    await page.getByRole("button", { name: "Import ZIP", exact: true }).click();
    await expect(page.getByRole("status")).toHaveText(`Imported ${customCatalogName}.`);
    await page.getByRole("link", { name: "Browse hardware", exact: true }).click();
    await expectStockAndCustomSearch(page);
    await page.getByRole("link", { name: "Model library", exact: true }).click();
    await page.getByLabel("CAD file").setInputFiles({
      name: importedFilename, mimeType: "model/stl", buffer: importedBytes,
    });
    await page.getByLabel("Name", { exact: true }).fill(importedName);
    await page.getByRole("button", { name: "Import model", exact: true }).click();
    await expect(page.getByRole("heading", { name: importedName })).toBeVisible();
    await expect(page.getByText("Private model", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Publish model", exact: true }).click();
    await expect(page.getByRole("button", { name: "Unpublish", exact: true })).toBeVisible();
    await page.getByRole("combobox", { name: "Theme", exact: true }).selectOption("dark");
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.close();
    await expect.poll(async () => {
      try { await fetch(`${origin}/healthz`); return false; } catch { return true; }
    }).toBe(true);
    await expect.poll(() => child!.exitCode).not.toBeNull();
    await cleanup(application, child);
    application = undefined;
    launched = await launch();
    application = launched.app;
    page = launched.page;
    const theme = page.getByRole("combobox", { name: "Theme", exact: true });
    await expect(theme).toHaveValue("dark");
    await expect(page.locator("body")).toHaveCSS("background-color", "rgb(17, 25, 35)");
    await theme.selectOption("system");
    await expectStockAndCustomSearch(page);
    await page.getByRole("link", { name: "Model library", exact: true }).click();
    await page.getByRole("link", { name: "Published models", exact: true }).click();
    await page.getByRole("link", { name: new RegExp(importedName) }).click();
    await expect(page.getByRole("heading", { name: importedName })).toBeVisible();
    const downloadedBytes = await saveDownload(
      application, path.join(state, importedFilename), importedFilename,
      page.getByRole("link", { name: "Download CAD file", exact: true }),
    );
    expect(downloadedBytes.equals(importedBytes)).toBe(true);
    await page.goto(new URL(listPath, page.url()).href);
    await expect(page.getByRole("heading", { name: "Žluťoučký 🔩" })).toBeVisible();
    await expect(page.locator(".line-item")).toHaveCount(1);
    await expect(page.getByLabel("Build status")).toHaveValue("in_progress");
    await expect(page.getByLabel("Build notes")).toHaveValue(
      "Verify the printed enclosure before assembly.",
    );
    await expect(page.getByLabel(/Completed quantity for/)).toHaveValue("1");
    await expect(page.getByRole("button", { name: "Reopen: Print enclosure" })).toBeVisible();
    await page.locator("#build-progress").screenshot({
      path: "test-results/desktop/retained-build-progress.png",
    });
    await page.screenshot({ path: "test-results/desktop/retained-list.png" });
    await page.goto(new URL(projectPath, page.url()).href);
    await expect(page.getByRole("heading", { name: "Enclosure upgrade" })).toBeVisible();
    await expect(page.getByRole("paragraph").filter({ hasText: "Reuse the saved hardware and checklist." }))
      .toBeVisible();
    await expect(page.getByRole("button", { name: "Reopen: Print enclosure" })).toBeVisible();
    const restartedOrigin = new URL(page.url()).origin;
    await page.close();
    await expect.poll(async () => {
      try { await fetch(`${restartedOrigin}/healthz`); return false; } catch { return true; }
    }).toBe(true);
    await expect.poll(() => child!.exitCode).not.toBeNull();
  } finally {
    await cleanup(application, child);
    await rm(state, { recursive: true, force: true });
  }
});

import { expect, test } from "@playwright/test";

test.beforeEach(async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Username").fill("e2e-admin");
  await page.getByLabel("Password").fill(process.env.E2E_PASSWORD ?? "e2e secure password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Hardware catalog" })).toBeVisible();
});

test("searches and opens a product with its official information", async ({ page }) => {
  await page.getByLabel("Search").fill("motor");
  await page.getByRole("button", { name: "Apply filters" }).click();
  const firstProduct = page.locator(".product-card").first();
  await expect(firstProduct).toBeVisible();
  await firstProduct.locator("a").click();
  await expect(page.getByRole("heading", { name: /variants and pricing/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Dimensions" })).toBeVisible();
});

test("filters suppliers across regions and returns to the filtered catalog", async ({ page }) => {
  await page.getByLabel("Supplier", { exact: true }).selectOption("bigtreetech");
  await expect(page).toHaveURL(/supplier_id=bigtreetech/);
  await expect(page.locator(".product-card").first()).toBeVisible();
  const labels = page.locator(".product-card .supplier-label");
  for (const label of await labels.all()) await expect(label).toContainText("BIGTREETECH");
  await page.getByLabel("Catalog region", { exact: true }).selectOption("eu");
  await expect(page.getByLabel("Supplier", { exact: true })).toHaveValue("bigtreetech");
  await expect(page.locator(".product-card").first()).toBeVisible();
  await page.locator(".product-card a").first().click();
  await expect(page.locator(".product-primary-facts")).toContainText("BIGTREETECH");
  await page.locator("a.brand").click();
  await expect(page.getByLabel("Supplier", { exact: true })).toHaveValue("bigtreetech");
  await expect(page.getByLabel("Catalog region", { exact: true })).toHaveValue("eu");
});

test("keeps pre-rename selections and sidebar preferences", async ({ page }) => {
  const first = page.locator("[data-product-select]").first();
  const id = await first.inputValue();
  await page.evaluate((productId) => {
    localStorage.removeItem("makersfridge-filters-collapsed");
    localStorage.removeItem("makersfridge-selection-v1");
    localStorage.setItem("makers-supply-filters-collapsed", "true");
    localStorage.setItem("makers-supply-catalog-selection-v1", JSON.stringify([
      { id: productId, name: "Migrated part", price: "", currency: "", image: "" },
    ]));
  }, id);
  await page.reload();
  await expect(page).toHaveTitle("Maker's Fridge");
  await expect(page.locator(".brand")).toContainText("Maker's Fridge");
  await expect(page.locator("#catalog-layout")).toHaveClass(/filters-collapsed/);
  await expect(page.locator("[data-product-select]").first()).toBeChecked();
  await page.locator("#selection-open").click();
  await expect(page.locator("#selection-items")).toContainText("Migrated part");
  const storage = await page.evaluate(() => ({
    sidebar: localStorage.getItem("makersfridge-filters-collapsed"),
    selection: JSON.parse(localStorage.getItem("makersfridge-selection-v1") ?? "[]"),
    legacy: localStorage.getItem("makers-supply-catalog-selection-v1"),
  }));
  expect(storage.sidebar).toBe("true");
  expect(storage.selection[0].id).toBe(id);
  expect(storage.legacy).toBeNull();
});

test("finds Raspberry Pi boards and ESP32 parts across manufacturers", async ({ page }) => {
  await page.getByLabel("Supplier", { exact: true }).selectOption("raspberry-pi");
  await expect(page.locator(".product-card")).toHaveCount(6);
  await expect(page.locator(".product-card").first()).toContainText("Raspberry Pi");
  await page.getByLabel("Supplier", { exact: true }).selectOption("");
  await page.getByLabel("Search").fill("ESP32");
  await page.getByRole("button", { name: "Apply filters" }).click();
  await expect(page.locator(".product-card .supplier-label").filter({ hasText: "Waveshare" }).first()).toBeVisible();
  await expect(page.locator(".product-card .supplier-label").filter({ hasText: "Espressif Systems" }).first()).toBeVisible();
});

test("distinguishes generic PC references from exact Noctua fan models", async ({ page }) => {
  await page.getByLabel("Supplier", { exact: true }).selectOption("noctua");
  await expect(page.locator(".product-card")).toHaveCount(4);
  await expect(page.getByRole("heading", { name: "Noctua NF-A9 PWM (92 mm)", exact: true })).toBeVisible();
  await expect(page.locator(".product-card .reference-badge")).toHaveCount(0);
  await page.getByLabel("Supplier", { exact: true }).selectOption("freecad-library");
  await expect(page.locator(".product-card")).toHaveCount(2);
  for (const badge of await page.locator(".product-card .reference-badge").all()) {
    await expect(badge).toBeVisible();
    await expect(badge).toHaveText("Generic reference");
  }
  await page.getByRole("heading", { name: "Generic 2.5-inch SATA drive (7 mm)", exact: true }).click();
  await expect(page.locator(".product-heading .reference-badge")).toBeVisible();
  await expect(page.locator(".reference-note")).toContainText("Verify the actual part");
  await expect(page.locator(".product-heading")).toContainText("MrFreez");
  await page.locator("a.brand").click();
  await page.getByLabel("Supplier", { exact: true }).selectOption("generic-pc");
  await expect(page.locator(".product-card")).toHaveCount(2);
  await page.getByRole("heading", { name: "Generic SFX PSU reference", exact: true }).click();
  await expect(page.locator(".product-heading .reference-badge")).toBeVisible();
  await expect(page.getByText("Documentation only; no CAD model attached", { exact: true })).toBeVisible();
  await expect(page.locator(".asset-card")).toHaveCount(0);
  const toggle = page.locator("[data-description-toggle]");
  if (await toggle.isVisible()) {
    const bounds = await toggle.boundingBox();
    const createList = await page.getByRole("link", { name: "Create a parts list" }).boundingBox();
    expect(bounds).not.toBeNull();
    expect(createList).not.toBeNull();
    expect(bounds!.y + bounds!.height).toBeLessThanOrEqual(createList!.y);
  }
  await page.screenshot({ path: "test-results/generic-sfx-reference.png", fullPage: true });
});

test("finds OpenBuilds rails, wheels and model-specific legacy steppers", async ({ page }) => {
  await page.getByLabel("Supplier", { exact: true }).selectOption("openbuilds");
  await expect(page).toHaveURL(/supplier_id=openbuilds/);
  await expect(page.getByRole("heading", { name: /OpenBuilds Solid V Wheel/ })).toBeVisible();
  await page.locator('a[href^="/products/openbuilds-v-slot-20x20-500mm?"]').click();
  await expect(page.locator(".product-primary-facts")).toContainText("OpenBuilds");
  await expect(page.getByRole("heading", { level: 1 })).toContainText(/legacy/i);
  await expect(page.locator(".asset-card").filter({ hasText: "OpenBuilds-STEP-Library-LICENSE.txt" })).toBeVisible();
  await page.locator("a.brand").click();
  await page.getByLabel("Search").fill("NEMA");
  await page.getByRole("button", { name: "Apply filters" }).click();
  await page.locator('a[href^="/products/openbuilds-nema17-legacy?"]').click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("NEMA 17");
  await expect(page.getByRole("heading", { level: 1 })).toContainText(/legacy/i);
  await expect(page.locator(".product-heading")).toContainText(/body|length/i);
});

test("renders an archived STL with the shaded model viewer", async ({ page }) => {
  await page.goto("/products/la024-030-micro-dc-motor-with-sh1-0");
  await page.getByRole("button", { name: "Preview 3D" }).first().click();
  const dialog = page.locator("#model-dialog");
  const viewer = page.locator("#model-viewer");
  await expect(dialog).toBeVisible();
  await expect(viewer).toHaveAttribute("aria-busy", "false", { timeout: 30_000 });
  await expect(viewer.locator("canvas")).toBeVisible();
  await expect(page.getByText("embedded 3MF colors and textures")).toBeVisible();
  await dialog.screenshot({ path: "test-results/shaded-stl-preview.png" });
});

test("renders embedded 3MF material data when available", async ({ page }) => {
  await page.goto("/products/aa004-bt2-6-socket-head-cap-self-tapping-screw-shcs");
  await page.locator('.preview-button[data-model-name$=".3mf"]').first().click();
  const viewer = page.locator("#model-viewer");
  await expect(viewer).toHaveAttribute("aria-busy", "false", { timeout: 30_000 });
  await expect(viewer.locator("canvas")).toBeVisible();
});

test("cancels a pending model preview and respects reduced motion in the next preview", async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/products/aa004-bt2-6-socket-head-cap-self-tapping-screw-shcs");
  const firstModel = page.locator('.preview-button[data-model-name$=".3mf"]').first();
  const secondModel = page.locator('.preview-button[data-model-name$=".stl"]').first();
  const firstUrl = new URL((await firstModel.getAttribute("data-model-url"))!, page.url()).href;
  const viewer = page.locator("#model-viewer");
  const dialog = page.locator("#model-dialog");
  const rotation = dialog.getByRole("button", { name: "Auto-rotate" });
  let release = (): void => {};
  const blocked = new Promise<void>((resolve) => { release = resolve; });
  await page.route(firstUrl, async (route) => {
    await blocked;
    await route.fulfill({ status: 503 }).catch(() => {});
  });
  try {
    await Promise.all([page.waitForRequest(firstUrl), firstModel.click()]);
    await expect(viewer).toHaveAttribute("aria-busy", "true");
    await Promise.all([
      page.waitForEvent("requestfailed", {
        predicate: (request) => request.url() === firstUrl,
        timeout: 5000,
      }),
      page.keyboard.press("Escape"),
    ]);
    await expect(dialog).toBeHidden();
    await secondModel.click();
    await expect(viewer).toHaveAttribute("aria-busy", "false", { timeout: 30_000 });
    await expect(viewer.locator("canvas")).toBeVisible();
    await expect(rotation).toHaveAttribute("aria-pressed", "false");
    await rotation.click();
    await expect(rotation).toHaveAttribute("aria-pressed", "true");
    await rotation.click();
    await expect(rotation).toHaveAttribute("aria-pressed", "false");
  } finally {
    release();
  }
});

test("reports unavailable WebGL and finishes its loading state", async ({ page }) => {
  await page.addInitScript(() => {
    const original = HTMLCanvasElement.prototype.getContext;
    Object.defineProperty(HTMLCanvasElement.prototype, "getContext", {
      value(this: HTMLCanvasElement, kind: string, ...args: unknown[]) {
        return /webgl/i.test(kind) ? null : Reflect.apply(original, this, [kind, ...args]);
      },
    });
  });
  await page.goto("/products/la024-030-micro-dc-motor-with-sh1-0");
  await page.getByRole("button", { name: "Preview 3D" }).first().click();
  await expect(page.locator("#model-viewer")).toHaveAttribute("aria-busy", "false");
  await expect(page.locator("#model-viewer")).toContainText("Download the model");
  await page.locator("#model-dialog .dialog-close").click();
  await expect(page.locator("#model-dialog")).not.toBeVisible();
});

test("browses and zooms the product image gallery", async ({ page }) => {
  await page.locator(".product-card a").first().click();
  const mainImage = page.locator("#gallery-main-image");
  await expect(mainImage).toBeVisible();
  await page.locator("[data-gallery-open]").click();
  const dialog = page.locator("#image-dialog");
  await expect(dialog).toBeVisible();
  await page.locator("[data-image-zoom-in]").click();
  await expect(page.locator("[data-image-zoom-reset]")).toHaveText("125%");
  await page.locator("#image-dialog .dialog-close").click();
  await expect(dialog).not.toBeVisible();
});

test("updates image-specific identifiers while browsing variants", async ({ page }) => {
  await page.goto("/products/bb001-compression-spring?region=eu");
  const partNumber = page.locator("[data-gallery-part-number-output]");
  const sku = page.locator("[data-gallery-skus-output]");
  await page.locator('[data-gallery-thumbnail][data-gallery-part-number="BB001"]').click();
  await expect(partNumber).toHaveText("BB001");
  await expect(sku).toContainText("EU");
  await page.locator('[data-gallery-thumbnail][data-gallery-part-number="BB002"]').click();
  await expect(partNumber).toHaveText("BB002");
  await expect(sku).toContainText("47966946132316");
});

test("filters automatically and switches responsive result layouts", async ({ page }) => {
  const category = page.getByLabel("Category");
  await Promise.all([
    page.waitForURL(/category=/),
    category.selectOption({ index: 1 }),
  ]);
  await expect(page.locator(".product-card").first()).toBeVisible();

  await page.getByTitle("List view").click();
  await expect(page.locator(".product-grid")).toHaveClass(/view-list/);
  await expect(page).toHaveURL(/view=list/);

  const layout = page.locator("#catalog-layout");
  await page.getByTitle("Collapse filters").click();
  await expect(layout).toHaveClass(/filters-collapsed/);
  await expect(page.getByTitle("Expand filters")).toBeVisible();
});

test("submits search and the complete price range together", async ({ page }) => {
  const originalUrl = page.url();
  await page.getByLabel("Search").fill("motor");
  await page.getByLabel("Minimum", { exact: true }).fill("1");
  const maximum = page.getByLabel("Maximum", { exact: true });
  await maximum.fill("1000");
  await maximum.blur();
  // A typing pause used to submit the search after 550 ms.
  await page.waitForTimeout(700);
  await expect(page).toHaveURL(originalUrl);
  await expect(maximum).toHaveValue("1000");
  await page.getByRole("button", { name: "Apply filters" }).click();
  await expect(page).toHaveURL((url) => (
    url.searchParams.get("q") === "motor"
    && url.searchParams.get("min_price") === "1"
    && url.searchParams.get("max_price") === "1000"
  ));
});

test("switches the global storefront scope across catalog and product pages", async ({ page }) => {
  const region = page.getByLabel("Catalog region");
  await expect(page.locator('#catalog-filters select[name="region"]')).toHaveCount(0);
  await Promise.all([
    page.waitForResponse((response) => (
      new URL(response.url()).pathname === "/region" &&
      new URL(response.url()).searchParams.get("region") === "eu"
    )),
    region.selectOption("eu"),
  ]);
  await expect(page.getByLabel("Catalog region")).toHaveValue("eu");

  await page.goto("/products/zk003-cyberbrick-hardware-kit");
  await expect(page.getByRole("heading", { name: "EU variants and pricing" })).toBeVisible();
  await expect(page.locator(".commerce-table thead")).not.toContainText("Region");
  await expect(page.locator(".commerce-table tbody tr").first()).toContainText("EUR");

  await Promise.all([
    page.waitForResponse((response) => (
      new URL(response.url()).pathname === "/region" &&
      new URL(response.url()).searchParams.get("region") === "global"
    )),
    page.getByLabel("Catalog region").selectOption("global"),
  ]);
  await expect(page.getByRole("heading", { name: "Regional variants and pricing" })).toBeVisible();
  await expect(page.locator(".commerce-table thead")).toContainText("Region");
  await page.goto("/");
  await expect(page.getByLabel("Catalog region")).toHaveValue("global");
});

test("keeps pagination compact and loads the next page while scrolling", async ({ page }) => {
  await page.goto("/?page=2&region=us");
  const previous = page.locator("[data-previous-page]");
  const next = page.locator("[data-next-page]");
  await expect(previous).toBeVisible();
  await expect(next).toBeVisible();
  const previousBounds = await previous.boundingBox();
  const nextBounds = await next.boundingBox();
  expect(previousBounds).not.toBeNull();
  expect(nextBounds).not.toBeNull();
  expect(previousBounds!.width).toBeLessThan(180);
  expect(nextBounds!.width).toBeLessThan(180);

  const initialCount = await page.locator(".product-card").count();
  const expectedTotal = await page.locator("[data-results-title]").getAttribute(
    "data-results-total",
  );
  await page.locator("[data-pagination]").scrollIntoViewIfNeeded();
  await expect.poll(() => page.locator(".product-card").count()).toBeGreaterThan(initialCount);
  await expect(page.locator("[data-results-title]")).toContainText(`of ${expectedTotal}`);
});

test("loads a mirrored product image", async ({ page }) => {
  const image = page.locator(".product-card img").first();
  await expect(image).toBeVisible();
  await expect.poll(() => image.evaluate((element: HTMLImageElement) => element.naturalWidth))
    .toBeGreaterThan(0);
});

test("centers foreground content inside result images", async ({ page }) => {
  await page.goto("/?q=xc001&region=us");
  const image = page.locator(".product-card .product-media img").first();
  const media = image.locator("..");
  await expect(image).toHaveCSS("object-fit", "contain");
  await expect(image).toHaveCSS("object-position", "50% 50%");
  const imageBounds = await image.boundingBox();
  const mediaBounds = await media.boundingBox();
  expect(imageBounds).not.toBeNull();
  expect(mediaBounds).not.toBeNull();
  expect(imageBounds!.y).toBeCloseTo(mediaBounds!.y, 0);
  expect(imageBounds!.height).toBeCloseTo(mediaBounds!.height, 0);
});

test("fits mobile screens and keeps filters accessible", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 740 });
  await expect(page.locator(".product-card").first()).toBeVisible();
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    .toBe(true);
  await page.getByTitle("Collapse filters").click();
  await expect(page.locator("#filter-panel")).toBeHidden();
  await page.getByTitle("Expand filters").click();
  await expect(page.locator("#filter-panel")).toBeVisible();
});

test("creates a parts list without choosing a region", async ({ page }) => {
  await page.getByRole("link", { name: "Parts lists" }).click();
  await page.getByLabel("Name").fill("Browser test BOM");
  await expect(page.getByLabel("Store region", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Create list" }).click();
  await expect(page.getByRole("heading", { name: "Browser test BOM" })).toBeVisible();
  await expect(page.getByText("Taxes, shipping, and currency conversion are not included.")).toBeVisible();
});

test("adds variants from two price sources to the same parts list", async ({ page }) => {
  await page.goto("/lists");
  await page.getByLabel("Name", { exact: true }).fill("Cross-region destination");
  await page.getByRole("button", { name: "Create list" }).click();
  const listPath = new URL(page.url()).pathname;
  await expect(page.getByRole("heading", { name: "Cross-region destination" })).toBeVisible();

  await page.goto("/products/bb001-compression-spring?region=us");
  await expect(page.getByRole("heading", { name: "USA variants and pricing" })).toBeVisible();
  await page.getByLabel("Add to list or project").selectOption({ label: "Cross-region destination" });
  const source = page.getByRole("combobox", { name: "Price source", exact: true });
  await expect(source).toHaveValue("global");
  const variants = page.getByRole("combobox", { name: "Variant", exact: true });
  const euOption = variants.locator('option[data-region="eu"]').first();
  await expect(euOption).toHaveJSProperty("disabled", true);
  await source.selectOption("eu");
  await expect(euOption).toHaveJSProperty("disabled", false);
  await expect(variants.locator('option[data-region="us"]').first()).toHaveJSProperty(
    "disabled", true,
  );
  await variants.selectOption({ label: await euOption.innerText() });
  await page.getByRole("button", { name: "Add item" }).click();
  await expect(page.getByRole("heading", { name: "Cross-region destination" })).toBeVisible();
  await expect(page.locator('.line-item a[href$="region=eu"]')).toHaveCount(1);

  await page.goto(`/products/bb001-compression-spring?region=eu&list_id=${listPath.split("/").pop()}`);
  await source.selectOption("us");
  const usOption = variants.locator('option[data-region="us"]').first();
  await expect(usOption).toHaveJSProperty("disabled", false);
  await variants.selectOption({ label: await usOption.innerText() });
  await page.getByRole("button", { name: "Add item" }).click();
  await expect(page.locator(".line-item")).toHaveCount(2);
  await expect(page.locator('.line-item a[href$="region=us"]')).toHaveCount(1);
});

test("saves build progress across reloads and exports a project ZIP", async ({ page }) => {
  await page.locator("[data-product-select]").first().check();
  await page.getByRole("button", { name: /Selected 1/ }).click();
  await page.getByLabel("Parts list or project").selectOption("__new__");
  await page.getByLabel("New list name").fill("Build progress browser test");
  await page.getByLabel("Price source").selectOption("eu");
  await page.getByLabel("Quantity for each product").fill("3");
  await page.getByRole("button", { name: "Add selected products" }).click();
  await page.getByLabel("Build status").selectOption("in_progress");
  await page.getByLabel("Build notes").fill("Print the enclosure, then assemble the hardware.");
  await page.getByRole("button", { name: "Save build", exact: true }).click();
  await page.getByLabel("New build step").fill("Print enclosure and check fit");
  await page.getByRole("button", { name: "Add step", exact: true }).click();
  await page.getByRole("button", { name: "Mark done: Print enclosure and check fit" }).click();
  await page.getByLabel(/Completed quantity for/).fill("2");
  await page.getByRole("button", { name: "Save progress", exact: true }).click();
  await page.reload();
  await expect(page.getByLabel("Build status")).toHaveValue("in_progress");
  await expect(page.getByLabel("Build notes")).toHaveValue(
    "Print the enclosure, then assemble the hardware.",
  );
  await expect(page.getByLabel(/Completed quantity for/)).toHaveValue("2");
  await expect(page.getByText("2 of 3 parts completed")).toBeVisible();
  await expect(page.getByRole("button", { name: "Reopen: Print enclosure and check fit" }))
    .toBeVisible();
  await expect(page.getByText("1 of 1 steps done")).toBeVisible();
  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export project ZIP", exact: true }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe("Build progress browser test.zip");
  expect(await download.failure()).toBeNull();
  await page.locator("#build-progress").screenshot({
    path: "test-results/build-progress-desktop.png",
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.locator("#build-progress").scrollIntoViewIfNeeded();
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    .toBe(true);
  await page.locator("#build-progress").screenshot({ path: "test-results/build-progress-mobile.png" });
});

test("keeps the add-to-list form inside a narrow product card", async ({ page }) => {
  await page.getByRole("link", { name: "Parts lists" }).click();
  await page.getByLabel("Name").fill("Responsive product form");
  await page.getByRole("button", { name: "Create list" }).click();
  await page.setViewportSize({ width: 1365, height: 768 });
  await page.goto("/products/clock-components-kit-011");

  const form = page.locator("#add-to-list");
  const card = page.locator(".product-heading");
  await expect(form).toBeVisible();
  const formBounds = await form.boundingBox();
  const cardBounds = await card.boundingBox();
  expect(formBounds).not.toBeNull();
  expect(cardBounds).not.toBeNull();
  expect(formBounds!.x).toBeGreaterThanOrEqual(cardBounds!.x);
  expect(formBounds!.x + formBounds!.width).toBeLessThanOrEqual(
    cardBounds!.x + cardBounds!.width + 1,
  );
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    .toBe(true);
});

test("pins product facts and expands a gallery-height description", async ({ page }) => {
  await page.setViewportSize({ width: 1365, height: 768 });
  await page.goto("/products/zk003-cyberbrick-hardware-kit");
  const gallery = page.locator(".gallery");
  const heading = page.locator(".product-heading");
  const description = page.locator("[data-product-description]");
  const toggle = page.locator("[data-description-toggle]");
  await expect(toggle).toBeVisible();
  await expect(description).toHaveCSS("text-align", "justify");
  const galleryBounds = await gallery.boundingBox();
  const headingBounds = await heading.boundingBox();
  const factsBounds = await page.locator(".product-primary-facts").boundingBox();
  const descriptionBounds = await description.boundingBox();
  expect(galleryBounds).not.toBeNull();
  expect(headingBounds).not.toBeNull();
  expect(factsBounds).not.toBeNull();
  expect(descriptionBounds).not.toBeNull();
  expect(headingBounds!.height).toBeCloseTo(galleryBounds!.height, 0);
  expect(factsBounds!.y).toBeLessThan(descriptionBounds!.y);

  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(toggle).toHaveText("Show less");
  await expect.poll(async () => (await heading.boundingBox())?.height ?? 0)
    .toBeGreaterThan(headingBounds!.height);
});

test("selects filtered catalog products into a new parts list", async ({ page }) => {
  await page.locator("[data-product-select]").first().check();
  await page.getByRole("button", { name: /Selected 1/ }).click();
  await expect(page.getByRole("heading", { name: "Selected hardware" })).toBeVisible();
  await page.getByLabel("Parts list or project").selectOption("__new__");
  await page.getByLabel("New list name").fill("Catalog picker BOM");
  await expect(page.getByLabel("Price source")).toHaveValue("global");
  await page.getByRole("button", { name: "Add selected products" }).click();
  await expect(page.getByRole("heading", { name: "Catalog picker BOM" })).toBeVisible();
  await expect(page.locator(".line-item")).toHaveCount(1);
  await expect(page.locator(".line-item")).toContainText("No regional store");
  await expect(page.getByRole("link", { name: "Browse and select products" })).toBeVisible();
});

test("tracks a maker project with a live catalog parts list", async ({ page }) => {
  await page.getByRole("link", { name: "Projects", exact: true }).click();
  await page.getByLabel("Name", { exact: true }).fill("Printer enclosure");
  await page.getByLabel("Description").fill("Fit a controller and check cable clearance.");
  await page.getByRole("button", { name: "Create project" }).click();
  const projectPath = new URL(page.url()).pathname;
  await expect(page.getByRole("heading", { name: "Printer enclosure" })).toBeVisible();
  await page.getByText("Edit project details", { exact: true }).click();
  await page.getByLabel("Private notes").fill("Measure the cable bend radius.");
  await page.getByLabel("Printer", { exact: true }).fill("Prusa MK4");
  await page.getByLabel("Material", { exact: true }).fill("PETG");
  await page.getByLabel("Reference links").fill("https://example.com/design");
  await page.getByRole("button", { name: "Save project" }).click();

  await page.getByRole("link", { name: "Add parts from catalog" }).click();
  await page.locator("[data-product-select]").first().check();
  await page.getByRole("button", { name: /Selected 1/ }).click();
  await expect(page.getByLabel("Parts list or project").locator("option:checked"))
    .toContainText("Printer enclosure (project)");
  await page.getByRole("button", { name: "Add selected products" }).click();
  const listPath = new URL(page.url()).pathname;
  await page.getByRole("link", { name: "Back to project" }).click();
  await expect(page).toHaveURL(new RegExp(`${projectPath}$`));
  await expect(page.locator(".line-item")).toHaveCount(1);
  await page.getByLabel("Build status").selectOption("in_progress");
  await page.getByRole("button", { name: "Save build" }).click();
  await expect(page).toHaveURL(new RegExp(`${projectPath}#build-progress$`));
  await page.getByLabel("New build step").fill("Check enclosure fit");
  await page.getByRole("button", { name: "Add step" }).click();
  await page.getByRole("button", { name: "Mark done: Check enclosure fit" }).click();
  await page.reload();
  await expect(page.getByRole("paragraph").filter({ hasText: "Measure the cable bend radius." }))
    .toBeVisible();
  await expect(page.getByText("Prusa MK4", { exact: true })).toBeVisible();
  await expect(page.getByText("PETG", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "https://example.com/design" })).toBeVisible();
  await expect(page.getByLabel("Build status")).toHaveValue("in_progress");
  await expect(page.getByRole("button", { name: "Reopen: Check enclosure fit" })).toBeVisible();

  await page.getByText("Delete project", { exact: true }).click();
  await page.getByRole("button", { name: "Delete project details" }).click();
  await expect(page.getByRole("heading", { name: "Projects", exact: true })).toBeVisible();
  await page.goto(listPath);
  await expect(page.locator(".line-item")).toHaveCount(1);
  await expect(page.getByRole("button", { name: "Reopen: Check enclosure fit" })).toBeVisible();
});

test("selection drawer keeps keyboard focus and restores it when closed", async ({ page }) => {
  const open = page.getByRole("button", { name: /Selected 0/ });
  await open.focus();
  await page.keyboard.press("Enter");
  const drawer = page.getByRole("dialog", { name: "Selected hardware" });
  await expect(drawer.getByRole("button", { name: "Close parts selection" })).toBeFocused();
  await page.keyboard.press("Tab");
  const list = drawer.getByLabel("Parts list or project");
  await expect(list).toBeFocused();
  await page.locator("#selection-open").evaluate((element: HTMLButtonElement) => element.focus());
  await expect(list).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();
  await expect(open).toBeFocused();
});

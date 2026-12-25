import assert from "node:assert/strict";

const labels = ["World", "What it did", "Checks", "What changed", "What it returned", "Verdict"];

// Check both directions of each relationship, including the five hidden panels.
async function relationships(inspector) {
  const tabs = inspector.getByRole("tab");
  assert.deepEqual(await tabs.allTextContents(), labels);
  const targets = await tabs.evaluateAll((items) => items.map((tab) => {
    const panel = document.getElementById(tab.getAttribute("aria-controls"));
    return {
      tab: tab.id,
      panel: panel?.id,
      linked: panel?.getAttribute("role") === "tabpanel" && panel.getAttribute("aria-labelledby") === tab.id,
      hidden: panel?.hidden,
      stop: tab.tabIndex,
    };
  }));
  assert.equal(new Set(targets.flatMap(({ tab, panel }) => [tab, panel])).size, 12);
  for (const [index, target] of targets.entries()) {
    assert(target.tab && target.panel && target.linked);
    assert.equal(target.hidden, index !== 1);
    assert.equal(target.stop, index === 1 ? 0 : -1);
  }
  assert.equal(await inspector.getByRole("tabpanel").count(), 1);
  return targets;
}

async function exercise(page, tabKey) {
  const inspector = page.locator("#case");
  const strip = inspector.getByRole("tablist", { name: "What to inspect" });
  const selected = strip.getByRole("tab", { selected: true });
  const panel = inspector.getByRole("tabpanel");
  const press = (key) => page.keyboard.press(key);
  const focused = async (item) => assert(await item.evaluate((el) => el === document.activeElement));

  await strip.evaluate((el) => el.scrollIntoView({ block: "center", behavior: "instant" }));
  await strip.getByRole("tab", { name: "What it did" }).focus();
  const y = await page.evaluate(() => scrollY);
  for (const [key, label] of [
    ["ArrowRight", "Checks"], ["ArrowRight", "What changed"], ["ArrowRight", "What it returned"],
    ["ArrowRight", "Verdict"], ["ArrowRight", "World"], ["ArrowLeft", "Verdict"],
    ["Home", "World"], ["End", "Verdict"], ["Home", "World"], ["ArrowRight", "What it did"],
  ]) {
    await press(key);
    assert.equal(await selected.innerText(), label, key);
    await focused(selected);
    assert.equal(await strip.locator('[tabindex="0"]').count(), 1);
    assert.equal(await selected.getAttribute("tabindex"), "0");
    assert.equal(await inspector.getByRole("tabpanel", { name: label, exact: true }).count(), 1);
    assert.equal(await panel.getAttribute("id"), await selected.getAttribute("aria-controls"));
    assert(await selected.evaluate((el) => {
      const tab = el.getBoundingClientRect();
      const strip = el.parentElement;
      const bar = strip.getBoundingClientRect();
      const fade = parseFloat(getComputedStyle(strip).paddingRight);
      return el.matches(":focus-visible") && parseFloat(getComputedStyle(el).outlineWidth) > 0 &&
        tab.left >= bar.left - 1 && tab.right <= bar.right - fade + 1;
    }), "selected tab or focus indicator clipped");
    assert.equal(await page.evaluate(() => scrollY), y, "tab navigation scrolled the page");
  }

  for (const key of ["ArrowDown", "ArrowUp"]) {
    assert(await selected.evaluate((el, key) =>
      el.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true })), key));
  }
  await press(tabKey);
  await focused(panel);
  await press("Shift+" + tabKey);
  await focused(selected);
  await press("Shift+" + tabKey);
  await focused(inspector.getByRole("link", { name: "Run this scenario yourself" }));
  await press(tabKey);
  await focused(selected);
  await press("ArrowRight");
  await press(tabKey);
  await press(tabKey);
  const rows = panel.getByRole("button");
  await focused(rows.first());
  await press(tabKey);
  await press("Enter");
  assert.equal(await rows.nth(1).getAttribute("aria-pressed"), "true");
  assert.equal(await panel.getByText("two-drafts", { exact: true }).count(), 2);

  await strip.getByRole("tab", { name: "What it did" }).click();
  await panel.getByText("event 1 of 27", { exact: true }).waitFor();
  await strip.getByRole("tab", { name: "Checks" }).click();
  assert.equal(await rows.first().getAttribute("aria-pressed"), "true");
  assert.equal(await rows.nth(1).getAttribute("aria-pressed"), "false");
  assert.equal(await panel.getByText("task-completed", { exact: true }).count(), 2);
}

export async function checkInspector(browser, base) {
  const engine = browser.browserType().name();
  const plain = await browser.newPage({ javaScriptEnabled: false });
  let initial;
  try {
    await plain.goto(base);
    initial = await relationships(plain.locator("#case"));
    await plain.getByRole("tabpanel").getByText("event 1 of 27", { exact: true }).waitFor();
  } finally {
    await plain.close();
  }

  for (const width of [320, 375, 1280]) {
    const page = await browser.newPage({ viewport: { width, height: 812 }, reducedMotion: "reduce" });
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on("pageerror", () => errors.push("page error"));
    page.on("console", (message) => { if (message.type() === "error") errors.push("console error"); });
    try {
      await page.goto(base, { waitUntil: "networkidle" });
      assert.deepEqual(await relationships(page.locator("#case")), initial, "hydration changed tab IDs");
      await exercise(page, engine === "webkit" ? "Alt+Tab" : "Tab");
      assert.deepEqual(errors, []);
      console.log(`  ok   ${engine} inspector at ${width}px`);
    } finally {
      await page.close();
    }
  }
}

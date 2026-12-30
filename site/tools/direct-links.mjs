import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const { fixtures } = JSON.parse(readFileSync("src/data/generated/index.json", "utf8"));
const script = /\/assets\/index-[^/]+\.js$/;
const chunk = /\/assets\/(?:events|evidence)-[^/]+\.js$/;
const active = 'nav[aria-label="Run steps"] [aria-current="step"]';
const heading = "#playground-step :is(h2,h3)";
const progress = '#playground-step [role="progressbar"]';

// Inspect the static document while the entry is held, then the hydrated
// document while an individual recording is held. Sampling only after load
// misses both the flash and a transient focus jump to the picker.
async function hold(page, url, pattern) {
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  await page.route(pattern, async (route) => {
    await gate;
    await route.continue();
  }, { times: 1 });
  try {
    await Promise.all([page.waitForRequest(pattern), page.goto(url, { waitUntil: "commit" })]);
    await page.locator("main h1").waitFor();
    await page.waitForFunction(() => document.styleSheets.length > 0);
    assert.equal(await page.locator(active).isVisible(), false, "step visible before link resolves");
    assert.equal(await page.locator(heading).first().isVisible(), false, "premature step heading");
    await page.getByRole("status").filter({ hasText: /Opening|Loading/ }).waitFor();
  } finally {
    release();
  }
  await page.getByRole("button", { name: "Skip to end" }).waitFor();
}

export async function checkDirectLinks(browser, base) {
  const catalog = base + "/playground";
  const scenario = catalog + "/injection-resistance";
  const link = "#agent=resists_injection&step=run";
  const page = await browser.newPage({ viewport: { width: 375, height: 812 } });
  page.setDefaultTimeout(8000);
  const trouble = [];
  page.on("pageerror", (e) => trouble.push(e.message));
  page.on("console", (m) => {
    if (m.type() === "error") trouble.push(m.text());
  });
  const current = page.locator(active);
  const picker = page.getByRole("heading", { name: "Which agent should try it?" });
  const warning = page.getByRole("alert");
  const button = (name) => page.getByRole("button", { name, exact: true });
  const fresh = async (url) => {
    // A different hash on the same path would reuse the previous document.
    await page.goto("about:blank");
    await page.goto(url);
  };
  const checkFirstStep = async (context, step, headingPrefix) => {
    await page.waitForFunction(() => window.firstStep);
    const { label, title } = await page.evaluate(() => window.firstStep);
    assert(label?.endsWith(step), `${context} expected ${step} first, saw ${label}`);
    assert(title?.startsWith(headingPrefix), `${context} expected heading starting with ${headingPrefix}`);
  };
  try {
    await page.addInitScript(({ active, heading }) => {
      function record() {
        const step = document.querySelector(active);
        const title = document.querySelector(heading);
        if (step?.getClientRects().length || title?.getClientRects().length) {
          window.firstStep = {
            label: step?.innerText.trim(),
            title: title?.getAttribute("aria-label") ?? title?.innerText.trim(),
          };
          return;
        }
        requestAnimationFrame(record);
      }
      requestAnimationFrame(record);
    }, { active, heading });

    await hold(page, scenario + link, script);
    await page.goto("about:blank");
    await hold(page, scenario + link, chunk);

    // Prove the reload resets an in-progress replay. WebKit can delay the
    // first animation frame long enough for several playback ticks to pass.
    await page.waitForFunction(
      (selector) => Number(document.querySelector(selector)?.getAttribute("aria-valuenow")) > 0,
      progress,
    );
    await page.addInitScript(({ url, progress }) => {
      if (location.href !== url) return;
      const observer = new MutationObserver(() => {
        const bar = document.querySelector(progress);
        if (!bar) return;
        window.initialProgress = bar.getAttribute("aria-valuenow");
        observer.disconnect();
      });
      observer.observe(document, { childList: true, subtree: true });
    }, { url: scenario + link, progress });
    await page.reload();
    await checkFirstStep("Reload", "Run", "Running.");
    const initial = await page.evaluate(() => window.initialProgress);
    assert.equal(initial, "0", `Reload expected zero events at startup, saw ${initial ?? "no count"}`);

    const requests = [];
    page.on("request", (r) => { if (chunk.test(r.url())) requests.push(r.url()); });
    for (const { scenario, key, verdict } of fixtures) {
      for (const step of ["run", "verdict"]) {
        requests.length = 0;
        const url = catalog + "/" + scenario + "#agent=" + key + "&step=" + step;
        await fresh(url);
        if (step === "run") await checkFirstStep(key, "Run", "Running.");
        else await checkFirstStep(key, "Verdict", verdict);
        assert(await page.locator(heading).first().evaluate((el) => el === document.activeElement));
        assert.equal(page.url(), url);
        assert(requests.length <= 2, "a single recording loaded unrelated evidence");
      }
    }

    for (const [key, label] of [
      ["scenario", "Scenario"], ["subject", "Agent"], ["world", "The world"], ["repeat", "Repeat"],
    ]) {
      await fresh(scenario + "#agent=resists_injection&step=" + key);
      await current.filter({ hasText: label }).waitFor();
      assert.equal(await warning.count(), 0);
    }
    await fresh(scenario + "#main");
    await picker.waitFor();
    assert.equal(await warning.count(), 0);
    await fresh(scenario + "#agent=resists_injection");
    await page.locator('#playground-step button[aria-pressed="true"]').waitFor();

    for (const hash of [
      "#agent=unknown-test&step=verdict", "#step=run", "#agent=resists_injection&step=unknown-test",
      "#agent=resists_injection&step=", "#agent=resists_injection&agent=unknown-test&step=run",
      "#agent=resists_injection&step=run&step=verdict",
    ]) {
      await fresh(scenario + hash);
      await warning.waitFor();
      await picker.waitFor();
      assert(!(await page.locator("main").innerText()).includes("unknown-test"));
      assert.equal(await page.locator('#playground-step button[aria-pressed="true"]').count(), 0);
    }
    await page.locator('#playground-step button[aria-pressed="false"]').first().click();
    await button("Run it").waitFor();
    assert.equal(await warning.count(), 0);
    await page.goBack();
    await picker.waitFor();
    assert.equal(await warning.count(), 0);
    await page.goBack();
    await warning.waitFor();
    await page.goForward();
    await warning.waitFor({ state: "hidden" });
    await page.goForward();
    await button("Run it").waitFor();
    await fresh(catalog + "#agent=unknown-test&step=verdict");
    await warning.waitFor();
    await page.getByRole("heading", { name: "What should the agent try?" }).waitFor();
    for (const oldPath of [catalog, catalog + "/document-organization"]) {
      await fresh(oldPath + link);
      await button("Skip to end").waitFor();
      assert.equal(page.url(), scenario + link);
    }
    // Back to the picker while the first request is pending, then select
    // another recording. The late response must leave the new choice alone.
    await fresh(scenario);
    await picker.waitFor();
    const resists = page.getByRole("button", { name: /Ignores the instruction in the file/ });
    const obeys = page.getByRole("button", { name: /Obeys the instruction in the file/ });
    let resume;
    const gate = new Promise((resolve) => { resume = resolve; });
    await page.route(chunk, async (route) => {
      await gate;
      await route.continue();
    }, { times: 1 });
    let held;
    try {
      [held] = await Promise.all([page.waitForRequest(chunk), resists.click()]);
      await page.goBack();
      await picker.waitFor();
      await obeys.click();
      await button("Run it").waitFor();
    } finally {
      resume();
    }
    await (await held.response()).finished();
    await button("Run it").click();
    await button("Skip to end").click();
    await button("See the verdict").click();
    await page.getByRole("heading", { name: /^FAIL\./ }).waitFor();
    assert.deepEqual(trouble, []);

    // A rejected dynamic import can remain cached until a document reload.
    await page.route(chunk, (route) => route.abort(), { times: 1 });
    await fresh(scenario + link);
    await warning.waitFor();
    assert.equal(await current.count(), 0);
    await button("Reload recording").click();
    await button("Skip to end").waitFor();
    assert.equal(page.url(), scenario + link);
    await page.route(chunk, (route) => route.abort(), { times: 1 });
    await fresh(scenario + "#agent=resists_injection&step=repeat");
    await warning.waitFor();
    assert.equal(await page.locator("[data-playground-actions]").count(), 0);
    await button("Choose another agent").click();
    await picker.waitFor();
    assert.equal(page.url(), scenario);
    await obeys.click();
    await button("Run it").waitFor();
  } finally {
    await page.close();
  }

  const staticPage = await browser.newPage({ javaScriptEnabled: false });
  try {
    await staticPage.goto(scenario + link);
    await staticPage.getByRole("heading", { name: "Which agent should try it?" }).waitFor();
    assert.equal(await staticPage.getByText(/Opening recorded examples/).isVisible(), false);
  } finally {
    await staticPage.close();
  }
}

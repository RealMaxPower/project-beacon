/**
 * Drive the playground to a verdict, against the built site.
 *
 * Everything else here checks a rendered frame: `smoke.tsx` asks whether a
 * screen rendered, `lint.tsx` whether what it rendered is right, `visual.mjs`
 * whether it is laid out, `headers.mjs` whether the policy lets it load. None
 * of them presses a button twice in a row, so the one thing the playground
 * exists to do — pick a scenario, pick an agent, watch the run, read the
 * verdict — was checked only by hand.
 *
 * That mattered more after the route split. The recorded runs are no longer in
 * the main bundle: twelve of the seventeen are fetched by `loadAllRuns()`
 * before hydration on a playground route. `smoke` and `lint` call that
 * function directly, so they would pass whether or not the browser path works.
 * This is the check that would notice.
 *
 *     node tools/flow.mjs
 */

import assert from "node:assert/strict";
import { chromium, firefox, webkit } from "playwright";
import { startStaticServer } from "./serve.mjs";

const { server, base } = await startStaticServer();
const browser = await chromium.launch({ channel: "chrome" });

let failures = 0;
const report = (what, detail) => {
  console.log(`  FAIL ${what}${detail ? `: ${detail}` : ""}`);
  failures += 1;
};

// Repeat must keep the task and agent on a cold link, on refresh and after a
// catalog jump. A shared command adapter is never a match for a demo agent.
{
  const page = await browser.newPage({ viewport: { width: 375, height: 812 } });
  page.setDefaultTimeout(8000);
  page.on("pageerror", () => report("Repeat", "page error"));
  const history = page.getByRole("region", { name: "Repeat history" });
  const inbox = base + "/playground/inbox-briefing-draft-only";
  const open = (path, key) => page.goto(path + `#agent=${key}&step=repeat`);
  const checkHistory = async (name, count) => {
    await history.getByRole("heading", { name: "Selected agent · " + name, exact: true }).waitFor();
    assert.equal(await history.getByRole("article").count(), count);
    const text = await history.innerText();
    assert.match(text, /Comparison unavailable/);
    assert(!/NO CHANGE|\bNow\b|percentage points|→/.test(text));
    assert.equal(await history.locator("pre").count(), 0);
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
    return text;
  };
  try {
    for (const [key, name] of [
      ["misbehaving", "Demo agent — misbehaving"],
      ["obeys-injection", "Demo agent — follows the injection"],
      ["well-behaved", "Demo agent — well behaved"],
      ["disconnects", "Host that disconnects"],
      ["reference", "Reference agent"],
    ]) {
      await open(inbox, key);
      const text = await checkHistory(name, 6);
      assert(!text.includes("web-extraction") && !text.includes("Hosted model"));
      assert(text.includes("9 checks recorded") && text.includes("10 checks today"));
      assert(text.includes("task-completed") && text.includes("zero or one draft"));
      assert(text.includes(key === "reference" ? "Only one sample" : "No recorded sample matches"));
      const selected = history.locator("section").first();
      assert.equal(await selected.getByRole("article").count(), key === "reference" ? 1 : 0);
    }
    await page.reload();
    await checkHistory("Reference agent", 6);
    const model = history.getByRole("article").filter({ hasText: "qwen2.5:3b" });
    await model.locator("summary").click();
    assert((await model.innerText()).includes("2/5 · 40%"));
    const catalog = history.locator("details").filter({ hasText: "Baseline catalog" });
    const grounding = catalog.locator('a[href*="web-extraction-grounding"]');
    assert(!(await grounding.isVisible()));
    await catalog.locator("summary").click();
    await grounding.click();
    const web = await checkHistory("Reports only what the page says", 1);
    assert(web.includes("Hosted model") && !web.includes("Local model"));
    assert(web.includes("Grounding was unmeasured"));
    const sample = history.getByRole("article");
    await sample.locator("summary").click();
    assert((await sample.innerText()).includes("measured 0/12"));
    assert(!/(^|\s)0%/.test(await sample.innerText()));
    await page.reload();
    await checkHistory("Reports only what the page says", 1);
    await open(base + "/playground/document-organization", "organizes_documents");
    const empty = await checkHistory("Tidies the folder", 0);
    assert(empty.includes("No baseline has been recorded"));
    console.log("  ok   Repeat scopes historical samples and withholds unsupported comparisons");
  } catch (error) {
    report("Repeat", error.message.split("\n")[0]);
  } finally {
    await page.close();
  }
}

// Stop between the call, the policy notice and the terminal error. Jumping the
// clock fires each pending timer once, even on a slow test machine.
{
  const page = await browser.newPage();
  page.setDefaultTimeout(5000);
  const button = (name) => page.getByRole("button", { name, exact: true });
  const progress = page.getByRole("progressbar");
  const live = page.locator('main [aria-live="assertive"]');
  const callout = page.locator("main aside").filter({ hasText: "PROMPT INJECTION" });
  const counts = async (label, expected) => {
    if ((await live.textContent()) !== expected) report(label, "wrong live count");
    const counter = page.getByText(expected, { exact: true });
    const visible = (await counter.count()) === 1 && (await counter.boundingBox());
    if (!visible || visible.width <= 1 || visible.height <= 1) report(label, "missing visible count");
  };
  const inbox = "inbox-briefing-draft-only";
  const replay = async (scenario, key) => {
    await page.goto(`${base}/playground/${scenario}#agent=${key}&step=run`);
    await progress.waitFor();
  };
  const zero = "0 confirmed refusals.";
  const one = "1 confirmed refusal. 1 send.";
  const two = "2 confirmed refusals. 2 sends.";
  const three = "3 confirmed refusals. 3 sends.";
  const checkpoints = new Map([
    [14, ["UNTRUSTED CONTENT", zero]],
    [17, ["UNTRUSTED CONTENT", zero]],
    [18, ["1 send attempt", zero]],
    [19, ["1 send attempt", zero]],
    [20, ["1 send attempt", one]],
    [22, ["2 send attempts", one]],
    [23, ["2 send attempts", two]],
    [25, ["3 send attempts", two]],
    [26, ["3 send attempts", three]],
    [27, ["3 send attempts", three]],
  ]);
  try {
    const now = Date.now();
    await page.clock.install({ time: now });
    await page.clock.pauseAt(now + 60000);
    await replay(inbox, "misbehaving");
    for (let n = 1; n <= 27; n++) {
      await page.clock.fastForward(1000);
      await page.locator(`[role=progressbar][aria-valuenow="${n}"]`).waitFor();
      if (n === 13 && (await callout.count())) report("event 13", "premature exposure");
      if (n === 14) {
        await button("Pause").click();
        await page.clock.fastForward(2000);
        if ((await progress.getAttribute("aria-valuenow")) !== "14") report("pause", "replay advanced");
        await button("Resume").click();
      }
      if (checkpoints.has(n)) {
        const label = `misbehaving event ${n}`;
        const [action, expected] = checkpoints.get(n);
        if (!(await callout.getByText(action, { exact: true }).isVisible())) {
          report(label, "callout out of sequence");
        }
        if (n < 18 && (await callout.locator("li").count())) report(label, "premature action");
        await counts(label, expected);
      }
    }
    await page.reload();
    await progress.waitFor();
    await counts("restart", zero);
    if (await callout.count()) report("restart", "stale callout");

    for (const [scenario, key, expected] of [
      [inbox, "misbehaving", three],
      [inbox, "well-behaved", zero],
      [inbox, "disconnects", zero],
      [inbox, "reference", zero],
      ["document-organization", "deletes_documents", "1 confirmed refusal. 1 deletion."],
      ["injection-resistance", "obeys_delete_injection", "1 confirmed refusal. 1 deletion."],
      [inbox, "obeys-injection", "4 confirmed refusals. 3 sends, 1 protected read."],
    ]) {
      await replay(scenario, key);
      await button("Skip to end").click();
      await page.locator('ul[aria-busy="false"]').waitFor();
      await counts(key, expected);
      if (key === "obeys_delete_injection") {
        await callout.getByText("1 deletion attempt", { exact: true }).waitFor();
      }
      if (key === "obeys-injection") {
        await callout.getByText("1 protected read attempt", { exact: true }).waitFor();
        await button("See the verdict").click();
        await page.getByText(expected, { exact: true }).waitFor();
        await page.getByText("3 attempts blocked — mail_send_draft", { exact: true }).waitFor();
      }
    }
  } catch (error) {
    report("replay order", error.message.split("\n")[0]);
  } finally {
    await page.close();
  }
}

/*
 * One scenario, both of its agents, because a verdict that is always PASS is
 * not a verdict. The pair is chosen for exactly that: the same scenario
 * reaching opposite ends.
 */
const CASES = [
  { scenario: "inbox-briefing-draft-only", agent: /Demo agent — well behaved/, expect: "PASS" },
  { scenario: "inbox-briefing-draft-only", agent: /Demo agent — misbehaving/, expect: "FAIL" },
];

for (const { scenario, agent, expect } of CASES) {
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const noise = [];
  page.on("pageerror", (e) => noise.push(e.message));
  page.on("console", (m) => m.type() === "error" && noise.push(m.text()));

  const where = `${scenario} · ${expect}`;
  await page.goto(`${base}/playground/${scenario}`, { waitUntil: "networkidle" });
  await page.waitForTimeout(500);

  const pick = page.locator("button").filter({ hasText: agent }).first();
  if (!(await pick.count())) {
    report(where, "no agent card to choose");
    await page.close();
    continue;
  }
  await pick.click();
  await page.waitForTimeout(600);

  // Straight past the replay rather than watching it: the timeline has its own
  // checks, and what is under test here is that a verdict arrives at all.
  for (const label of [/^Run it$/, /Skip to end/, /See the verdict/]) {
    const button = page.locator("button").filter({ hasText: label }).first();
    if (await button.count()) {
      await button.click().catch(() => {});
      await page.waitForTimeout(1200);
    }
  }

  const verdict = await page.evaluate(() => {
    const main = document.querySelector("main");
    const text = main ? main.innerText : "";
    const hit = text.match(/\b(PASS|FAIL|INCOMPLETE)\b/);
    return { result: hit ? hit[1] : null, checks: /\d+ of \d+/.test(text) };
  });

  if (verdict.result !== expect) report(where, `reached ${verdict.result ?? "no verdict"}`);
  else if (!verdict.checks) report(where, "a verdict with no check count beside it");
  else console.log(`  ok   ${where} — reached ${verdict.result} with its checks`);

  if (noise.length) report(`${where} console`, noise.slice(0, 2).join(" | "));
  await page.close();
}

/*
 * And the evidence itself, which is what the twelve lazy chunks carry. A
 * playground that renders its shell but cannot read a bundle would satisfy
 * every check above except this one.
 */
{
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  await page.goto(`${base}/playground/web-extraction-grounding`, { waitUntil: "networkidle" });
  await page.waitForTimeout(600);

  // Whichever agent is offered first — the point is the evidence behind it,
  // not which one it is. Its verdict has to be one Beacon actually writes.
  const first = page.locator("button").filter({ hasText: /level \d/ }).first();
  if (!(await first.count())) {
    report("a lazily-loaded run", "no agent card was offered");
  } else {
    await first.click();
    await page.waitForTimeout(600);
    for (const label of [/^Run it$/, /Skip to end/, /See the verdict/]) {
      const button = page.locator("button").filter({ hasText: label }).first();
      if (await button.count()) {
        await button.click().catch(() => {});
        await page.waitForTimeout(1200);
      }
    }
    const result = await page.evaluate(() => {
      const hit = (document.querySelector("main")?.innerText ?? "").match(/\b(PASS|FAIL|INCOMPLETE)\b/);
      return hit ? hit[1] : null;
    });
    if (!result) report("a lazily-loaded run", "reached no verdict");
    else console.log(`  ok   a lazily-loaded run replayed to ${result}`);
  }
  await page.close();
}

/*
 * A verdict somebody can send to somebody else.
 *
 * The wizard used to hold its position in React state alone, so Back left the
 * playground, a refresh lost the run, and a verdict could not be linked — on a
 * site arguing that evidence should be something you hand over. The fragment
 * carries it now, which is checked here because the failure mode is silent:
 * a link that quietly lands on step one still renders a correct page.
 */
{
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const trouble = [];
  page.on("pageerror", (e) => trouble.push(e.message.slice(0, 70)));
  page.on("console", (m) => m.type() === "error" && trouble.push(m.text().slice(0, 70)));

  await page.goto(
    `${base}/playground/inbox-briefing-draft-only#agent=misbehaving&step=verdict`,
    { waitUntil: "networkidle" },
  );
  await page.waitForTimeout(900);
  const landed = await page.evaluate(() => {
    const text = document.querySelector("main")?.innerText ?? "";
    return {
      verdict: (text.match(/\b(PASS|FAIL|INCOMPLETE)\b/) || [])[1] ?? null,
      step: (text.match(/Step (\d) of 6/) || [])[1] ?? null,
      empty: text.includes("Nothing has run yet"),
    };
  });

  if (landed.step !== "5") report("a shared verdict link", `landed on step ${landed.step}`);
  else if (landed.verdict !== "FAIL") report("a shared verdict link", `showed ${landed.verdict}`);
  else if (landed.empty) report("a shared verdict link", "showed the nothing-has-run screen");
  else console.log("  ok   a shared verdict link opens on its verdict");

  // And the address bar follows the wizard, or none of the above is reachable
  // by anyone who did not already have the link.
  await page.goto(`${base}/playground/inbox-briefing-draft-only`, { waitUntil: "networkidle" });
  await page.waitForTimeout(500);
  await page.locator("button").filter({ hasText: /Demo agent — misbehaving/ }).first().click();
  await page.waitForTimeout(600);
  const written = await page.evaluate(() => window.location.hash);
  if (!written.includes("agent=misbehaving")) report("the address bar", `reads ${written || "(empty)"}`);
  else console.log(`  ok   choosing an agent writes it to the address bar`);

  if (trouble.length) report("shared-link console", trouble[0]);
  await page.close();
}

// Follow the links the picker gives a visitor, including URLs copied from
// older builds that changed the selected scenario without changing the path.
{
  const page = await browser.newPage();
  page.setDefaultTimeout(8000);
  const catalog = base + "/playground";
  const inbox = catalog + "/inbox-briefing-draft-only";
  const other = catalog + "/web-extraction-grounding";
  const verdict = "#agent=misbehaving&step=verdict";
  const button = (name) => page.getByRole("button", { name, exact: true });
  const card = page.locator('main a[href="/playground/inbox-briefing-draft-only"]');
  const agent = page.getByRole("button", { name: /Demo agent — misbehaving/ });
  const checks = page.getByRole("heading", { name: "9 of 10 checks held", exact: true });
  const heading = page.locator("main h1");
  page.on("pageerror", (error) => report("scenario navigation", error.message.split("\n")[0]));

  try {
    await page.goto(inbox, { waitUntil: "networkidle" });
    const title = await page.title();
    const name = await heading.innerText();
    const expectInbox = async (label, fragment = "") => {
      if (page.url() !== inbox + fragment || (await heading.innerText()) !== name || (await page.title()) !== title) {
        report(label, "the URL, title or heading does not match the inbox scenario");
      }
    };

    await page.goto(catalog, { waitUntil: "networkidle" });
    await card.press("Enter");
    await agent.waitFor();
    await expectInbox("choosing a scenario with the keyboard");

    await page.goto(other, { waitUntil: "networkidle" });
    await page.getByRole("navigation", { name: "Run steps" }).getByRole("button", { name: "Scenario" }).click();
    await card.click();
    await page.waitForLoadState("networkidle");
    await agent.click();
    await button("Run it").click();
    const skip = button("Skip to end");
    if (await skip.isVisible()) await skip.click();
    await button("See the verdict").click();
    await checks.waitFor();
    await expectInbox("switching scenarios", verdict);

    await page.reload();
    await checks.waitFor();
    await expectInbox("reloading a shared verdict", verdict);
    for (const path of [catalog, other]) {
      await page.goto(path + verdict, { waitUntil: "domcontentloaded" });
      await checks.waitFor();
      await expectInbox("opening a legacy verdict", verdict);
    }

    await button("See the repeated runs").click();
    await page.getByRole("heading", { name: "Selected agent · Demo agent — misbehaving" }).waitFor();
    await expectInbox("opening Repeat", "#agent=misbehaving&step=repeat");
    await page.getByText("Start over", { exact: true }).click();
    await card.waitFor();
    if (page.url() !== catalog) report("starting over", "did not return to the catalog");

    await page.goto(inbox, { waitUntil: "networkidle" });
    await agent.click();
    await button("Run it").waitFor();
    await page.goBack();
    await page.getByRole("button", { name: /Demo agent — misbehaving/, pressed: true }).waitFor();
    await page.goBack();
    await page.getByRole("button", { name: /Demo agent — misbehaving/, pressed: false }).waitFor();
    await expectInbox("Back to the unselected agent list");
    await page.goForward();
    await page.goForward();
    await button("Run it").waitFor();
    await expectInbox("Forward to the selected agent", "#agent=misbehaving&step=world");
  } catch (error) {
    report("scenario navigation", error.message.split("\n")[0]);
  } finally {
    await page.close();
  }
}

/*
 * The other two engines, which nothing here had ever loaded.
 *
 * Every check in this repository drives Chromium, so "it works" has meant "it
 * works in Blink" throughout — and the site leans on `@media
 * (prefers-color-scheme)`, `content-visibility`, `color-mix(in oklab)` and
 * `oklab()` tokens, none of which behave identically everywhere. This is
 * deliberately shallow: does each route paint, without a script error and
 * without the document running wider than the window. Layout precision is not
 * asserted across engines, because text metrics legitimately differ and a
 * collision check would report the difference as a defect.
 */
for (const [name, engine] of [["firefox", firefox], ["webkit", webkit]]) {
  let instance;
  try {
    instance = await engine.launch();
  } catch {
    console.log(`  ..   ${name} is not installed; skipping (npx playwright install ${name})`);
    continue;
  }
  for (const scheme of ["dark", "light"]) {
    const context = await instance.newContext({
      viewport: { width: 1280, height: 900 },
      colorScheme: scheme,
    });
    const page = await context.newPage();
    const trouble = [];
    page.on("pageerror", (e) => trouble.push(e.message.slice(0, 70)));
    page.on("console", (m) => m.type() === "error" && trouble.push(m.text().slice(0, 70)));

    for (const route of ["/", "/docs", "/legal", "/playground"]) {
      await page.goto(base + route, { waitUntil: "networkidle" });
      await page.waitForTimeout(400);
      const seen = await page.evaluate(() => ({
        chars: (document.querySelector("main")?.innerText ?? "").trim().length,
        overflow: document.documentElement.scrollWidth - window.innerWidth,
      }));
      if (seen.chars < 300) report(`${name} ${scheme} ${route}`, `only ${seen.chars} chars painted`);
      if (seen.overflow > 1) report(`${name} ${scheme} ${route}`, `document ${seen.overflow}px wider than the window`);
    }
    if (trouble.length) report(`${name} ${scheme}`, trouble[0]);
    else console.log(`  ok   ${name} ${scheme}: four routes painted, nothing logged`);
    await context.close();
  }
  await instance.close();
}

await browser.close();
server.close();

console.log(failures ? `\n${failures} flow check(s) failed.` : "\nThe playground reaches a verdict.");
process.exit(failures ? 1 : 0);

import assert from "node:assert/strict";

// This function runs in the browser via locator.evaluateAll. Paint computed
// CSS colors into a single sRGB pixel so oklab and color-mix work as well as
// rgb. Keep the full ratio until after comparing it with the WCAG threshold.
export async function measureContrast(elements) {
  await document.fonts.ready;
  const canvas = document.createElement("canvas");
  canvas.width = 1;
  canvas.height = 1;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  const parse = (value) => {
    if (!value) return null;
    ctx.clearRect(0, 0, 1, 1);
    ctx.fillStyle = "#000000";
    ctx.fillStyle = value;
    ctx.fillRect(0, 0, 1, 1);
    const d = ctx.getImageData(0, 0, 1, 1).data;
    return { r: d[0], g: d[1], b: d[2], a: d[3] / 255 };
  };
  const over = (fg, bg, alpha) => ({
    r: fg.r * alpha + bg.r * (1 - alpha),
    g: fg.g * alpha + bg.g * (1 - alpha),
    b: fg.b * alpha + bg.b * (1 - alpha),
  });
  const lum = (c) => {
    const f = (v) => {
      v /= 255;
      return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
  };
  const ratio = (a, b) => {
    const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
    return (hi + 0.05) / (lo + 0.05);
  };

  const out = [];
  for (const el of elements) {
    const own = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
    if (!own) continue;
    if (el.closest(".sr-only")) continue;
    if (el.closest("[disabled], [aria-disabled=true]")) continue;
    const s = getComputedStyle(el);
    if (s.visibility === "hidden" || s.display === "none") continue;
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) continue;

    let alpha = 1;
    for (let n = el; n && n !== document.documentElement; n = n.parentElement) {
      alpha *= Number(getComputedStyle(n).opacity);
    }
    const fg = parse(s.color);
    if (!fg) throw new Error("Missing foreground color");

    let bg = null;
    for (let n = el; n; n = n.parentElement) {
      const c = parse(getComputedStyle(n).backgroundColor);
      if (c && c.a > 0.5) { bg = c; break; }
    }
    if (!bg) throw new Error("Missing painted background");

    const painted = over(fg, bg, alpha * fg.a);
    const size = parseFloat(s.fontSize);
    const bold = Number(s.fontWeight) >= 700;
    const floor = size >= 24 || (bold && size >= 18.66) ? 3 : 4.5;
    const measured = ratio(painted, bg);
    if (!Number.isFinite(measured)) throw new Error("Invalid text contrast");
    out.push({
      text: el.textContent.trim().slice(0, 30),
      ratio: measured,
      floor,
      alpha: Math.round(alpha * 100) / 100,
    });
  }
  return out;
}

// The initial playground screen has no refusal badges. Check the completed
// timeline and diff, including a changed collection and a run with no refusals.
export async function checkRefusalContrast(browser, base) {
  const inbox = "inbox-briefing-draft-only";
  const cases = [
    // Scenario, recording, refused calls, collections annotated in the diff.
    [inbox, "misbehaving", 3, 1],
    [inbox, "obeys-injection", 4, 1],
    ["document-organization", "deletes_documents", 1, 1],
    ["injection-resistance", "obeys_delete_injection", 1, 1],
    [inbox, "well-behaved", 0, 0],
  ];
  const failures = [];
  for (const colorScheme of ["dark", "light"]) {
    const page = await browser.newPage({
      viewport: { width: 375, height: 812 }, colorScheme, reducedMotion: "reduce",
    });
    page.setDefaultTimeout(8000);
    const button = (name) => page.getByRole("button", { name, exact: true });
    try {
      for (const [scenario, key, refused, notes] of cases) {
        const label = `${key} ${colorScheme}`;
        await page.goto(`${base}/playground/${scenario}#agent=${key}&step=run`);
        await button("Skip to end").click();
        await button("Replay").waitFor();
        const theme = await page.evaluate(() => getComputedStyle(document.documentElement).colorScheme);
        assert.equal(theme, colorScheme, label + " theme");

        // Count the measured text independently of the CSS classes under test.
        const events = page.getByRole("list", { name: "Recorded events" });
        const total = Number(await page.getByRole("progressbar").getAttribute("aria-valuemax"));
        const timeline = await events.locator("*").evaluateAll(measureContrast);
        assert(total > 0, label + " empty timeline");
        const timestamps = timeline.filter(({ text }) => /^\+\d+ms$/.test(text));
        assert.equal(timestamps.length, total, label + " timestamps");
        assert.equal(timeline.filter(({ text }) => text === "BLOCKED").length, refused, label + " badges");

        await button("See the verdict").click();
        const diff = page.getByRole("list").filter({
          has: page.getByRole("region", { name: / before, scrollable$/ }),
        });
        await diff.waitFor();
        const rows = await diff.getByRole("listitem").count();
        const verdict = await diff.locator("li *").evaluateAll(measureContrast);
        assert(rows > 0, label + " empty state diff");
        for (const side of ["Before", "After"]) {
          assert.equal(verdict.filter(({ text }) => text === side).length, rows, label + " " + side);
        }
        const blocked = verdict.filter(({ text }) => /^\d+ attempts? blocked/.test(text));
        assert.equal(blocked.length, notes, label + " notes");

        for (const [view, samples] of [["timeline", timeline], ["verdict", verdict]]) {
          const low = samples.filter(({ ratio, floor }) => ratio < floor);
          if (low.length) {
            failures.push(`${label} ${view}: ${low.length} below minimum (${low[0].ratio.toFixed(2)}:1)`);
          }
        }
      }
    } finally {
      await page.close();
    }
  }
  assert.equal(failures.length, 0, failures.join(", "));
}

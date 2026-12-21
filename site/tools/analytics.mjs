import assert from "node:assert/strict";

// Stand in for the edge script only. Use the real SDK queue and the app's
// filter. Deliberately pass extra fields and a decorated URL through it.
// Forward everything it returns so a missing or permissive filter is visible.
function analyticsDouble() {
  let filter = (event) => event;
  const marker = "synthetic-probe";
  const send = async (command, data) => {
    if (command === "beforeSend") {
      filter = data;
      return;
    }
    const url = location.href + "?run=" + marker + "#agent=misbehaving&step=verdict";
    const event = filter({ type: command, url, evidence: "m-999", id: marker });
    if (event) {
      await fetch("/_vercel/insights/view", {
        method: "POST",
        body: JSON.stringify({ ...data, event }),
      });
    }
  };
  window.va = send;
  for (const args of window.vaq ?? []) send(...args);
  window.rejectedProbes = [
    { type: "event", url: location.href },
    { type: "pageview", url: location.origin + "/playground/" + marker },
    { type: "pageview", url: "https://example.invalid" + location.pathname },
    { type: "pageview", url: "https://[" },
    { type: "pageview", url: "" },
  ].every((event) => filter(event) === null);
}

export async function checkAnalytics(browser, base) {
  const page = await browser.newPage({ serviceWorkers: "block" });
  const requests = [];
  const errors = [];
  page.on("pageerror", () => errors.push("script error"));
  await page.route("**/*", (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== base) {
      errors.push("off-origin request");
      return route.abort();
    }
    if (
      url.pathname.startsWith("/_vercel/") ||
      request.method() !== "GET" ||
      ["xhr", "fetch", "ping"].includes(request.resourceType())
    ) {
      requests.push(request);
    }
    if (url.pathname === "/_vercel/insights/script.js") {
      return route.fulfill({
        contentType: "text/javascript",
        body: `(${analyticsDouble.toString()})();`,
      });
    }
    return route.continue();
  });

  try {
    for (const path of ["/", "/docs", "/legal"]) {
      requests.length = 0;
      await page.goto(base + path, { waitUntil: "networkidle" });
      assert.equal(requests.length, 2, "require a script request and a captured pageview");
      const [script, view] = requests;
      assert.equal(script.url(), base + "/_vercel/insights/script.js");
      assert.equal(script.method(), "GET");
      assert.equal(view.url(), base + "/_vercel/insights/view");
      assert.equal(view.method(), "POST");
      assert.equal((await view.response())?.status(), 200);
      for (const request of requests) {
        const headers = await request.allHeaders();
        assert(!headers.referer && !headers.cookie);
        assert(!/synthetic-probe|m-999|misbehaving/.test(JSON.stringify(headers)));
      }
      const expected = { route: path, path, event: { type: "pageview", url: base + path } };
      assert(view.postData() === JSON.stringify(expected), "unexpected analytics payload");
      assert(await page.evaluate(() => window.rejectedProbes));
      assert.equal(await page.locator("script[data-disable-auto-track='1']").count(), 1);
    }

    for (const path of [
      "/playground",
      "/playground/inbox-briefing-draft-only",
      "/playground/inbox-briefing-draft-only#agent=misbehaving&step=verdict",
      "/synthetic-probe",
      "/docs?run=synthetic-probe",
      "/#agent=misbehaving&step=verdict",
      "/legal",
    ]) {
      await page.goto("about:blank");
      requests.length = 0;
      const referer = path === "/legal" ? base + "/synthetic-probe" : undefined;
      const response = await page.goto(base + path, { waitUntil: "networkidle", referer });
      assert.equal(response.status(), path === "/synthetic-probe" ? 404 : 200);
      if (referer) assert(await page.evaluate(() => !!document.referrer));
      assert.equal(requests.length, 0, "unexpected request on an excluded visit");
      assert(await page.evaluate(() => !window.va));
    }
    assert.deepEqual(errors, []);
  } finally {
    await page.close();
  }
}

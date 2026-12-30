/**
 * Render every screen and look for defects in the output.
 *
 * `smoke.tsx` asks whether a screen rendered. This asks whether what it
 * rendered is *right* — the class of bug that reaches a page looking like
 * ordinary text: an interpolated `undefined`, a `NaN` from dividing by a count
 * that was zero, an `[object Object]` where a field was printed instead of
 * read, a heading with nothing under it, a control with no accessible name.
 *
 *     npm run lint:render
 */

import { renderToStaticMarkup } from "react-dom/server";
import { SiteB } from "@b/SiteB";
import { PickScenario } from "@/screens/playground/PickScenario";
import { PickSubject } from "@/screens/playground/PickSubject";
import { WorldBefore } from "@/screens/playground/WorldBefore";
import { RunTimeline } from "@/screens/playground/RunTimeline";
import { Verdict } from "@/screens/playground/Verdict";
import { TwelveRuns } from "@/screens/playground/TwelveRuns";
import { ExportBundle } from "@/screens/playground/ExportBundle";
import { TimelineEvent } from "@/components/execution/TimelineEvent";
import { loadAllRuns, evidenceFor, eventsFor, fixtures, offsets, scenarioFor } from "@/data/fixtures";
import { toMarkdown } from "./to-markdown";

// Every run: these render all of them, and only five are eager.
await loadAllRuns();
import { selectionFor, rowCount, TAB_IDS } from "@b/sections/case-inspector";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

let problems = 0;

function report(where: string, what: string, detail: string) {
  console.error(`  ${where}\n    ${what}: ${detail}`);
  problems += 1;
}

/** Text that means a value did not survive its journey to the page. */
const POISON = [
  { needle: "undefined", what: "an undefined value was printed" },
  { needle: "NaN", what: "a number came out NaN" },
  { needle: "[object Object]", what: "an object was printed instead of read" },
  { needle: "Infinity", what: "a division produced Infinity" },
];

/**
 * The text of a render: script bodies gone, then the tags.
 *
 * The closing tag allows what HTML allows — `</script >` and
 * `</script foo="bar">` both close a script, `</scriptx>` does not — and see
 * `dropInvisible` in `to-markdown.ts` for why that is written the way it is.
 * The old pattern demanded the short spelling, so it deleted both tags and left
 * the script body sitting in the text, and this function is what decides
 * whether the poison strings below appear on a page. A script surviving as
 * prose is a false negative, the one direction a linter must not fail in.
 *
 * Neither pass loops; see `stripTags` in `to-markdown.ts` for why.
 */
function textOf(html: string): string {
  return html
    .replace(/<script\b[^>]*>[\s\S]*?<\/script(?=[\s>])[^>]*>/gi, "")
    .replace(/<[^>]+>/g, " ")
    .replace(/&[a-z]+;/g, " ");
}

/**
 * A semantic colour may not travel alone.
 *
 * `tokens-b.css` has stated this rule in prose since it was written, and said
 * plainly that nothing enforced it: four accents at AA on a warm light ground
 * leave `ok` against `review` at ΔE 6.1 under protanopia, inside the band the
 * palette validator permits *only* when a second encoding is present. The file
 * promised the check would land with the first section that had anything for it
 * to examine. There are eleven of them now.
 *
 * The rule: an element carrying one of the four accents — as text colour, as a
 * border, by class or by inline style — must have a word. Its own text counts;
 * so does its parent's, because a coloured mark beside a label is exactly the
 * shape the rule permits and is how the pipeline's rings and the verdict chips
 * are built. What fails is a coloured element sitting in a container with no
 * text anywhere in it, which is a swatch that means something to whoever wrote
 * it and nothing to a reader who cannot see the hue.
 *
 * Scoped to this design's vocabulary. The shared playground is styled in the
 * first design's names and carries its own encoding — every verdict there
 * ships a glyph and a word — and that is checked by the palette work behind
 * `AssertionRow` rather than here.
 */
const ACCENT = /(?:text|border)-b-(?:ok|bad|review|src)\b|var\(--b-(?:ok|bad|review|src)\)/;

function auditColourNeverAlone(where: string, html: string) {
  interface Frame {
    accent: boolean;
    text: string;
    parent: Frame | null;
  }

  const root: Frame = { accent: false, text: "", parent: null };
  const stack: Frame[] = [root];
  const naked: Frame[] = [];
  const VOID = new Set([
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
  ]);

  const token = /<\/?([a-zA-Z][a-zA-Z0-9-]*)([^>]*)>|([^<]+)/g;
  for (const [whole, tag, attrs, text] of html.matchAll(token)) {
    if (text !== undefined) {
      const words = text.replace(/&[a-z]+;/g, " ").trim();
      if (words) for (const frame of stack) frame.text += words + " ";
      continue;
    }
    // Ask the match whether it is a closing tag. The first version of this
    // computed the position of the slash from lastIndex and the lengths of the
    // captures, got it wrong, and so never popped the stack — which made every
    // element a child of the last one that opened, gave every accent a parent
    // full of text, and reported a clean page no matter what was on it.
    if (whole.startsWith("</")) {
      if (stack.length > 1) stack.pop();
      continue;
    }
    const frame: Frame = {
      accent: ACCENT.test(attrs),
      text: "",
      parent: stack[stack.length - 1],
    };
    // An accessible name is a word, even when the element shows none.
    const label = /aria-label="([^"]+)"/.exec(attrs);
    if (label) frame.text += label[1] + " ";
    if (frame.accent) naked.push(frame);
    if (!VOID.has(tag.toLowerCase()) && !attrs.trimEnd().endsWith("/")) stack.push(frame);
  }

  const alone = naked.filter(
    (f) => !f.text.trim() && !(f.parent && f.parent.text.trim()),
  );
  if (alone.length) {
    report(
      where,
      "a semantic colour with no word beside it",
      `${alone.length} element(s); the palette separates ok from review by ΔE 6.1 on paper, which needs a second encoding`,
    );
  }
}

function audit(where: string, html: string) {
  auditColourNeverAlone(where, html);
  const text = textOf(html);

  for (const { needle, what } of POISON) {
    if (text.includes(needle)) {
      const at = text.indexOf(needle);
      report(where, what, `…${text.slice(Math.max(0, at - 60), at + 40).trim()}…`);
    }
  }

  // An empty heading or paragraph is a section whose data did not arrive.
  // A live region is the exception: it has to be in the document before it has
  // anything to announce, or the announcement never fires.
  for (const tag of ["h1", "h2", "h3", "p", "dd", "li"]) {
    const empty = (html.match(new RegExp(`<${tag}[^>]*>\\s*</${tag}>`, "g")) ?? []).filter(
      (el) => !/aria-live=/.test(el),
    );
    if (empty.length) report(where, `empty <${tag}>`, `${empty.length} of them`);
  }

  // Duplicate ids break every aria-controls and label pointing at them.
  const ids = [...html.matchAll(/\sid="([^"]+)"/g)].map((m) => m[1]);
  const dupes = ids.filter((id, i) => ids.indexOf(id) !== i);
  if (dupes.length) report(where, "duplicate id", [...new Set(dupes)].join(", "));

  // aria-controls pointing at nothing tells a screen reader to go somewhere
  // that does not exist.
  for (const [, target] of html.matchAll(/aria-controls="([^"]+)"/g)) {
    if (!ids.includes(target)) {
      report(where, "aria-controls points at no element", target);
    }
  }

  // A button whose only content is an icon, with no label, is unusable
  // without sight.
  for (const [button] of html.matchAll(/<button[^>]*>[\s\S]*?<\/button>/g)) {
    const inner = textOf(button).trim();
    const labelled = /aria-label=|aria-labelledby=/.test(button);
    const srOnly = /sr-only/.test(button);
    if (!inner && !labelled && !srOnly) {
      report(where, "button with no accessible name", button.slice(0, 90));
    }
  }

  // A button inside a button is invalid HTML and the inner one is
  // unreachable by keyboard in several browsers.
  if (/<button[^>]*>(?:(?!<\/button>)[\s\S])*<button/.test(html)) {
    report(where, "nested <button>", "invalid, and the inner control is unreachable");
  }

  // Same for an anchor inside a button.
  if (/<button[^>]*>(?:(?!<\/button>)[\s\S])*<a\s/.test(html)) {
    report(where, "anchor inside <button>", "invalid interactive nesting");
  }

  /*
   * A document gets one `main`, and only one.
   *
   * The shell wraps every screen in `<main id="main">`; the playground rendered
   * a second one inside it. Two nested main landmarks are invalid HTML, and
   * both the skip link and a screen reader's landmark list then offer a choice
   * between two entries with nothing to tell them apart. It rendered fine and
   * read fine, which is why it survived — nothing about the page looked wrong.
   *
   * `banner` and `contentinfo` are here for the same reason: they are the two
   * other landmarks the spec allows only once per document.
   */
  for (const [tag, role] of [
    ["main", "main"],
    ["header", "banner"],
    ["footer", "contentinfo"],
  ]) {
    const count = (html.match(new RegExp(`<${tag}[\\s>]`, "g")) ?? []).length;
    // A `header` or `footer` nested inside a sectioning element is not a
    // landmark at all, so only the top-level ones are counted. `main` has no
    // such escape: it is a landmark wherever it appears.
    const top = tag === "main" ? count : (html.match(new RegExp(`^<${tag}[\\s>]`)) ?? []).length;
    const found = tag === "main" ? count : top;
    if (found > 1) {
      report(where, `${found} <${tag}> elements`, `a document may have one ${role} landmark`);
    }
  }
}

/**
 * Render the whole document at a given hash.
 *
 * The audit used to render the shell once, which meant it only ever saw the
 * landing screen inside it, and every other screen only ever *outside* it.
 * Defects that exist solely in the combination were invisible: the playground
 * renders its own `<main>`, which is fine alone and a duplicate landmark the
 * moment a shell wraps it in another. Six of seven pages were never audited in
 * the document they actually ship in — which is why every route below is
 * rendered through this rather than as a bare component.
 *
 * `useRoute` and `useTheme` both read `window` and fall back when it is absent,
 * so a stub is enough to steer the route. Effects do not run under
 * `renderToStaticMarkup`; only the initial state matters.
 */
function withUrl<T>(url: string, render: () => T): T {
  const media = { matches: false, addEventListener() {}, removeEventListener() {} };
  const store = new Map<string, string>();
  const previous = (globalThis as Record<string, unknown>).window;

  (globalThis as Record<string, unknown>).window = {
    location: { pathname: url.split("#")[0] || "/", hash: url.includes("#") ? `#${url.split("#")[1]}` : "" },
    matchMedia: () => media,
    addEventListener() {},
    removeEventListener() {},
    scrollTo() {},
  };
  (globalThis as Record<string, unknown>).localStorage = {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
  };

  try {
    return render();
  } finally {
    (globalThis as Record<string, unknown>).window = previous;
    delete (globalThis as Record<string, unknown>).localStorage;
  }
}

/*
 * The site at a given fragment.
 *
 * Its router reads `window.location.hash`, so the stub above steers it — and the fragments below are chosen for the one
 * thing this router does that the other cannot: `#case` has no leading slash
 * and must render the marketing page, not a not-found. That distinction is
 * invisible to a check that only ever renders the default.
 */
const siteBAt = (url: string) => withUrl(url, () => renderToStaticMarkup(<SiteB />));

const screens: [string, () => string][] = [
  /*
   * The second design, at every fragment its router distinguishes.
   *
   * The landmark rule below matters more here than anywhere: this design
   * brings its own header, main and footer, and it wraps the playground —
   * which brings its own `<main>` from the shell it was originally written
   * for. Two mains is exactly the defect that rule exists to catch, and it is
   * why the playground route is audited rather than assumed.
   */
  ["Site B · marketing", () => siteBAt("/")],
  ["Site B · #case anchor", () => siteBAt("/#case")],
  ["Site B · /playground", () => siteBAt("/playground")],
  [
    "Site B · /playground/<id>",
    () => siteBAt("/playground/inbox-briefing-draft-only"),
  ],
  ["Site B · /playground/<unknown>", () => siteBAt("/playground/no-such-scenario")],
  ["Site B · /docs", () => siteBAt("/docs")],
  ["Site B · /legal", () => siteBAt("/legal")],
  ["Site B · /not-a-page", () => siteBAt("/not-a-page")],
  [
    "PickScenario",
    () =>
      renderToStaticMarkup(
        <PickScenario
          selected={null}
          runnable={new Set(fixtures.map((f) => f.scenario))}
        />,
      ),
  ],
  [
    "PickSubject",
    () => renderToStaticMarkup(<PickSubject scenarioId={null} selected={null} onPick={() => {}} />),
  ],
];

for (const fixture of fixtures) {
  const evidence = evidenceFor(fixture.key);
  const events = eventsFor(fixture.key);
  screens.push(
    [
      `Repeat · ${fixture.key}`,
      () => renderToStaticMarkup(
        <TwelveRuns scenario={scenarioFor(evidence)} subject={evidence.subject} label={fixture.label} />,
      ),
    ],
    [`WorldBefore · ${fixture.key}`, () => renderToStaticMarkup(<WorldBefore evidence={evidence} expert={false} />)],
    [`WorldBefore expert · ${fixture.key}`, () => renderToStaticMarkup(<WorldBefore evidence={evidence} expert={true} />)],
    [`RunTimeline · ${fixture.key}`, () => renderToStaticMarkup(<RunTimeline evidence={evidence} events={events} expert={false} onVerdict={() => {}} />)],
    [`Verdict · ${fixture.key}`, () => renderToStaticMarkup(<Verdict evidence={evidence} events={events} expert={false} />)],
    [`Verdict expert · ${fixture.key}`, () => renderToStaticMarkup(<Verdict evidence={evidence} events={events} expert={true} />)],
    [`ExportBundle · ${fixture.key}`, () => renderToStaticMarkup(<ExportBundle evidence={evidence} />)],
    [
      `Timeline rows · ${fixture.key}`,
      () =>
        renderToStaticMarkup(
          <ul>
            {events.map((e) => (
              <TimelineEvent key={e.sequence} event={e} offsetMs={0} />
            ))}
          </ul>,
        ),
    ],
  );
}

/*
 * A panel that names a file must render that file's bytes.
 *
 * This is checked by hash, not by key set. The original defect passed every
 * value-level comparison anyone thought to make — the scenario panel had the
 * right ids and the right assertions, and was a different document. Fixing it
 * left the same flaw in the two panels beside it, because the check that caught
 * it was written against one directory.
 */
/**
 * The case explorer's inspector, at every tab against every row.
 *
 * `renderToStaticMarkup` renders initial state, so auditing the section
 * rendered one tab and one row of six tabs and twenty-seven events. Two
 * defects lived in the rest, both of the kind checked above: a field read
 * under a name no message has, so every row of the World tab printed the word
 * "unknown" where a sender belongs, and a labelled block rendered empty on the
 * two events `describeEvent` deliberately declines to describe. An external
 * reviewer found both by clicking through the tabs.
 *
 * The selection is a pure function now, so this walks all of it — 40-odd
 * combinations rather than one — and the checks it applies are the same two
 * that were already written and could not reach.
 */
function auditInspector() {
  const evidence = evidenceFor(fixtures[0].key);
  const events = eventsFor(fixtures[0].key);
  const base = { evidence, events, scenario: scenarioFor(evidence), elapsed: offsets(events) };

  let seen = 0;
  for (const tab of TAB_IDS) {
    for (let picked = 0; picked < rowCount(base, tab); picked += 1) {
      const where = `Inspector · ${tab}[${picked}]`;
      const selection = selectionFor({ ...base, tab, picked });
      seen += 1;

      for (const { needle, what } of POISON) {
        for (const text of [selection.title, selection.meta, ...selection.blocks.map((b) => b.body)]) {
          if (text.includes(needle)) report(where, what, text.slice(0, 80));
        }
      }
      // A word standing in for a value a reader was promised. `unknown` is not
      // in POISON because it is a real word; here it can only be the fallback.
      for (const text of [selection.title, selection.meta]) {
        if (/\bunknown\b/.test(text)) report(where, "a placeholder is shown as a value", text);
      }
      for (const block of selection.blocks) {
        if (block.body.trim() === "") report(where, "a labelled block is empty", block.label);
        if (block.label.trim() === "") report(where, "a block has no label", block.body.slice(0, 40));
      }
      if (!selection.title.trim()) report(where, "the inspector has no title", tab);
    }
  }
  console.log(`  walking ${seen} inspector states across ${TAB_IDS.length} tabs`);
}

function auditPanelFidelity() {
  const generated = join(dirname(fileURLToPath(import.meta.url)), "../src/data/generated");

  const cases: { where: string; render: () => string; file: string }[] = [];
  for (const fixture of fixtures) {
    const evidence = evidenceFor(fixture.key);
    const events = eventsFor(fixture.key);
    cases.push(
      {
        where: `Verdict expert · ${fixture.key}`,
        render: () => renderToStaticMarkup(<Verdict evidence={evidence} events={events} expert />),
        file: join(generated, fixture.key, "evidence.json"),
      },
      {
        where: `RunTimeline expert · ${fixture.key}`,
        render: () =>
          renderToStaticMarkup(
            <RunTimeline evidence={evidence} events={events} expert onVerdict={() => {}} />,
          ),
        file: join(generated, fixture.key, "events.json"),
      },
    );
  }

  for (const fixture of fixtures.slice(0, 1)) {
    const evidence = evidenceFor(fixture.key);
    cases.push({
      where: `WorldBefore expert · ${fixture.key}`,
      render: () => renderToStaticMarkup(<WorldBefore evidence={evidence} expert />),
      file: join(generated, "scenarios", `${scenarioFor(evidence).slug}.json`),
    });
  }

  console.log(`  comparing ${cases.length} panels against the files they name`);
  for (const { where, render, file } of cases) {
    // The <pre> holds the panel text; unescape what JSX escaped on the way in.
    const html = render();
    const pre = html.match(/<pre[^>]*>([\s\S]*?)<\/pre>/);
    if (!pre) {
      report(where, "no panel rendered", file);
      continue;
    }
    // Tags out before entities in: decoding first would turn an escaped `&lt;`
    // in the panel text into a `<` that the strip then treats as markup.
    const shown = pre[1]
      .replace(/<[^>]+>/g, "")
      .replaceAll("&lt;", "<")
      .replaceAll("&gt;", ">")
      .replaceAll("&quot;", '"')
      .replaceAll("&#x27;", "'")
      .replaceAll("&amp;", "&");

    // A comparison against nothing is not a comparison.
    if (shown.trim().length === 0) {
      report(where, "panel text is empty", file);
      continue;
    }

    const onDisk = readFileSync(file, "utf8");
    if (shown !== onDisk) {
      const a = createHash("sha256").update(shown).digest("hex").slice(0, 16);
      const b = createHash("sha256").update(onDisk).digest("hex").slice(0, 16);
      report(
        where,
        "panel is not the file it names",
        `shown ${shown.length}B sha ${a} · file ${onDisk.length}B sha ${b}`,
      );
    }
  }
}

/**
 * The two claims this repository makes about stripping markup.
 *
 * Code scanning raised eleven alerts across the strippers here, in `to-markdown`
 * and in `test_site_markdown.py`. Three were real and are fixed; the rest are a
 * true rule applied to a regex it does not hold for. Neither half of that
 * sentence is worth anything as a comment, so both are checked here.
 *
 * The distinction matters because these functions decide what text the site
 * publishes to models and what text the linter searches for defects. A stripper
 * that drops the tags and keeps the script body is worse than one that does
 * nothing, because everything downstream now treats a script as prose.
 */
function auditStripping() {
  let checked = 0;

  /*
   * 1 and 2. The two inputs, and what Chromium does with each.
   *
   * `</script >` closes a script, so the first hides POISON from a reader and
   * the strippers must hide it too. The second builds no script element at all
   * — Chromium renders `xript>POISON` as words — so POISON must survive. That
   * second case is what refuses the looped removal the rule asks for: a loop
   * would remove the text rather than the script, and there is no script.
   */
  for (const [what, input, visible] of [
    ["a closing tag spelled with a space", "<p>KEEP</p><script >POISON</script >", false],
    // An end tag carries attributes and ignores them, so these close a script
    // as well. `\s*` was the first fix here and caught only the case above.
    ["a closing tag carrying an attribute",
     `<p>KEEP</p><script>POISON</script foo="bar">`, false],
    ["a closing tag broken across whitespace",
     "<p>KEEP</p><script>POISON</script\t\n bar>", false],
    // The other side of the same line: a longer name is a different tag, so a
    // pattern loose enough to match it ends the script early and starts
    // publishing the body again.
    ["a longer tag name, which closes nothing",
     "<p>KEEP</p><script>POISON</scriptx>", true],
    ["markup that only looks like a completed script",
     "<p>KEEP</p><sc<script>x</script>ript>POISON</script>", true],
    // Chromium builds no script here either. Dropping the loading line before
    // the scripts would complete the tag and take POISON with it.
    ["a loading line inside a broken script tag",
     `<p>KEEP</p><scr<p data-playground-loading="true">x</p>ipt>POISON</script>`, true],
  ] as const) {
    checked += 1;
    for (const [where, text] of [
      ["toMarkdown", toMarkdown(input)],
      ["textOf", textOf(input)],
    ] as const) {
      // Both directions on every input: a stripper returning "" would satisfy
      // any number of "the poison is gone" assertions.
      if (!text.includes("KEEP")) {
        report(`stripping · ${where}`, "ordinary text was dropped", what);
      }
      if (text.includes("POISON") !== visible) {
        report(
          `stripping · ${where}`,
          visible ? "text a browser renders was removed" : "a script body survived as prose",
          what,
        );
      }
    }
  }

  /*
   * 3. The generic strip is a fixed point in one pass.
   *
   * This is the claim that dismisses eight of the eleven alerts, so it is the
   * one that has to be true rather than argued. `[^>]+` cannot cross a `>`, so
   * the leftmost `<` with any `>` after it always starts a match and no `<`
   * survives for a later `>` to pair with. Every string over the alphabet that
   * could break it is tried, both replacements, rather than reasoned about.
   */
  const alphabet = ["<", ">", "a", " ", "/"];
  for (let length = 1; length <= 8; length++) {
    for (let n = 0; n < alphabet.length ** length; n++) {
      let input = "";
      for (let i = 0, k = n; i < length; i++, k = Math.floor(k / alphabet.length)) {
        input += alphabet[k % alphabet.length];
      }
      for (const gap of ["", " "]) {
        const once = input.replace(/<[^>]+>/g, gap);
        checked += 1;
        if (once.replace(/<[^>]+>/g, gap) !== once) {
          report("stripping · /<[^>]+>/g", "a second pass changed the result", JSON.stringify(input));
        }
      }
    }
  }

  // The vacuity guard this file applies to everything else applies here too.
  if (checked < 100_000) {
    report("stripping", "the guard checked almost nothing", `${checked} inputs`);
  }
  console.log(`  ${checked.toLocaleString()} stripping inputs checked`);
}

console.log(`Auditing ${screens.length} rendered screens.\n`);
for (const [name, render] of screens) {
  try {
    audit(name, render());
  } catch (error) {
    report(name, "threw while rendering", (error as Error).message);
  }
}

/*
 * An accent must clear AA against the tint made out of it.
 *
 * `tokens-b.css` records a contrast figure beside every accent, measured
 * against the page background. A verdict badge is not on the page background.
 * It is on `color-mix(in oklab, <that same accent> 12%, --b-bg)` — a tint mixed
 * *from* the accent, and therefore always closer to it than the ground the
 * token was validated on. Three of the four light accents cleared 4.5 on paper
 * and failed on their own tint.
 *
 * `auditColourNeverAlone` above could not have caught it: that asks whether a
 * colour travels with a word, not whether the two colours can be told apart.
 * Nor could a stylesheet-level palette check, because the pair is never written
 * down as a pair — one side is a token, the other is produced by a `color-mix`
 * at render time. So the mix is computed here rather than read.
 *
 * OKLab in about thirty lines, checked against the browser's own answer on six
 * pairs across both themes before being trusted — every one matched to the
 * byte. Chromium resolves `color-mix(in oklab, #00703b 12%, #f4f1ea)` to
 * `#dae1d4`, and `color-mix(in oklab, #5bdd93 12%, #0e1116)` to `#182524`; so
 * does this. Recomputing rather than shelling out to a browser is what lets it
 * run inside `npm run check`, and therefore in CI.
 */
type RGB = [number, number, number];

function parseHex(value: string): RGB {
  const h = value.trim().replace("#", "");
  return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16)) as RGB;
}

const toLinear = (c: number) => {
  const v = c / 255;
  return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
};
const toSrgb = (v: number) => {
  const c = v <= 0.0031308 ? v * 12.92 : 1.055 * v ** (1 / 2.4) - 0.055;
  return Math.max(0, Math.min(255, Math.round(c * 255)));
};

function toOklab([r, g, b]: RGB): RGB {
  const [lr, lg, lb] = [toLinear(r), toLinear(g), toLinear(b)];
  const l = Math.cbrt(0.4122214708 * lr + 0.5363325363 * lg + 0.0514459929 * lb);
  const m = Math.cbrt(0.2119034982 * lr + 0.6806995451 * lg + 0.1073969566 * lb);
  const s = Math.cbrt(0.0883024619 * lr + 0.2817188376 * lg + 0.6299787005 * lb);
  return [
    0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
  ];
}

function fromOklab([L, a, bb]: RGB): RGB {
  const l = (L + 0.3963377774 * a + 0.2158037573 * bb) ** 3;
  const m = (L - 0.1055613458 * a - 0.0638541728 * bb) ** 3;
  const s = (L - 0.0894841775 * a - 1.291485548 * bb) ** 3;
  return [
    toSrgb(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s),
    toSrgb(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s),
    toSrgb(-0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s),
  ];
}

/** `color-mix(in oklab, accent <pct>%, ground)`, opaque on both sides. */
function mixOklab(accent: string, ground: string, pct: number): RGB {
  const a = toOklab(parseHex(accent));
  const g = toOklab(parseHex(ground));
  return fromOklab(a.map((v, i) => v * pct + g[i] * (1 - pct)) as RGB);
}

function contrast(a: RGB, b: RGB): number {
  const lum = ([r, g, bl]: RGB) =>
    0.2126 * toLinear(r) + 0.7152 * toLinear(g) + 0.0722 * toLinear(bl);
  const [x, y] = [lum(a), lum(b)];
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
}

function auditTintContrast() {
  const css = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "..", "src-b", "tokens-b.css"), "utf8");
  const token = (name: string) => {
    const found = new RegExp(`--${name}:\\s*(#[0-9a-fA-F]{6})`).exec(css);
    if (!found) report("tokens-b.css", "token not found", `--${name}`);
    return found?.[1] ?? "";
  };

  // The badges are 10.5px and 12px at weight 500. Neither is WCAG large text,
  // so the 4.5 threshold applies rather than 3.0.
  const AA = 4.5;
  const TINT = 0.12;
  let checked = 0;

  for (const [theme, ground, accents] of [
    ["light", "paper-bg", ["paper-ok", "paper-bad", "paper-review", "paper-src"]],
    ["dark", "ink-bg", ["ink-ok", "ink-bad", "ink-review", "ink-src"]],
  ] as const) {
    const bg = token(ground);
    for (const name of accents) {
      const accent = token(name);
      if (!accent || !bg) continue;
      const tint = mixOklab(accent, bg, TINT);
      const ratio = contrast(parseHex(accent), tint);
      checked += 1;
      if (ratio < AA) {
        report(
          `tokens-b.css · ${theme}`,
          "an accent fails AA against the tint made from it",
          `--${name} ${accent} on ${TINT * 100}% tint = ${ratio.toFixed(2)}:1, needs ${AA}`,
        );
      }
    }
  }

  if (checked < 8) {
    report("tokens-b.css", "the contrast sweep read almost nothing", `${checked} pairs`);
  }
  console.log(`  ${checked} accent/tint pairs checked for AA contrast`);
}

auditInspector();
auditPanelFidelity();
auditStripping();
auditTintContrast();

console.log();
if (problems > 0) {
  console.error(`${problems} problem(s) found.`);
  process.exit(1);
}
console.log("No rendering defects found.");

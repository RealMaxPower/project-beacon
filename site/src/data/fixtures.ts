/**
 * Load the recorded runs.
 *
 * Everything here is imported from `generated/`, which is written by
 * `site/tools/build_fixtures.py` running the real scenarios. Nothing in this
 * module authors a value; where a number is needed it is computed from the
 * bundle, because a figure typed twice eventually disagrees with itself and
 * this site's whole argument is that displayed evidence should be checkable
 * against its source.
 */

import type {
  Baseline,
  Facts,
  BeaconEvent,
  Evidence,
  Fixture,
  FixtureIndex,
  ScenarioSummary,
} from "./types";

import indexJson from "./generated/index.json";
import scenariosJson from "./generated/scenarios.json";
import baselinesJson from "./generated/baselines.json";
import factsJson from "./generated/facts.json";

/*
 * The recorded bundles, loaded once as text and parsed here.
 *
 * They used to be imported twice — once as JSON for the screens, once as raw
 * text for the expert panels — which shipped every byte of every run twice and
 * left two representations that could drift apart. Parsing the text the panel
 * displays means the screen and the panel cannot disagree: there is one copy,
 * and the panel shows it verbatim.
 */
/*
 * Two globs, because the marketing page needs five runs and the playground
 * needs all seventeen.
 *
 * Every run used to be eager, so the landing page downloaded 444KB of recorded
 * evidence to render a section that reads one bundle. The runs below are the
 * ones the marketing page renders synchronously — `misbehaving` for the case
 * explorer, the integrity panel and the pipeline; the whole inbox-briefing set
 * for the hero's "same state, three verdicts"; `fixtures[0]` for the recorded
 * limitations. They are named here rather than derived, which couples this
 * list to those sections — and the coupling is safe in the direction that
 * matters: `readBundle` throws for a run it has no text for, the prerender
 * renders every marketing page at build time, so getting this list wrong fails
 * the build rather than a visitor.
 */
const eagerSources = import.meta.glob(
  "./generated/{misbehaving,well-behaved,obeys-injection,disconnects,reference}/*.json",
  { eager: true, query: "?raw", import: "default" },
) as Record<string, string>;

/** Every run, fetched on demand. Only the playground asks. */
const lazySources = import.meta.glob("./generated/*/*.json", {
  query: "?raw",
  import: "default",
}) as Record<string, () => Promise<string>>;

const idFor = (path: string) => {
  const parts = path.split("/");
  return `${parts.at(-2)}/${parts.at(-1)}`;
};

const bundleByKey = new Map<string, string>(
  Object.entries(eagerSources).map(([path, text]) => [idFor(path), text]),
);

/**
 * Pull in the runs that are not already here.
 *
 * Called by the entry before hydrating a playground route, and by the
 * prerender before rendering one, so every consumer below stays synchronous —
 * which is the point. Making `evidenceFor` async would have reached every
 * screen, every tool and every test for a transfer saving.
 */
export async function loadAllRuns(): Promise<void> {
  await Promise.all(
    Object.entries(lazySources).map(async ([path, load]) => {
      const id = idFor(path);
      if (!bundleByKey.has(id)) bundleByKey.set(id, await load());
    }),
  );
}

const parsed = new Map<string, unknown>();

function readBundle<T>(key: string, file: string): T {
  const id = `${key}/${file}`;
  if (!parsed.has(id)) {
    const text = bundleByKey.get(id);
    if (!text) throw new Error(`No ${file} recorded for ${key}. Rerun build_fixtures.py.`);
    parsed.set(id, JSON.parse(text));
  }
  return parsed.get(id) as T;
}

/** The recorded `evidence.json` or `events.json` for a run, as written. */
export function bundleSource(key: string, file: "evidence.json" | "events.json"): string {
  const text = bundleByKey.get(`${key}/${file}`);
  if (!text) throw new Error(`No ${file} recorded for ${key}. Rerun build_fixtures.py.`);
  return text;
}

export const fixtureIndex = indexJson as unknown as FixtureIndex;
export const fixtures: Fixture[] = fixtureIndex.fixtures;
export const scenarios = scenariosJson as unknown as ScenarioSummary[];
export const baselines = baselinesJson as unknown as Baseline[];
export const facts = factsJson as unknown as Facts;

export function evidenceFor(key: string): Evidence {
  return readBundle<Evidence>(key, "evidence.json");
}

export function eventsFor(key: string): BeaconEvent[] {
  return readBundle<BeaconEvent[]>(key, "events.json");
}

/**
 * The scenario a run was graded against, with its world attached.
 *
 * `evidence.scenario` is not enough: it records which scenario ran, but the
 * fixtures and the tool surface are stripped out of the bundle. Both are read
 * from `scenarios.json`, which `build_fixtures.py` exports from the scenario
 * files themselves.
 */
export function scenarioFor(evidence: Evidence): ScenarioSummary {
  const found = scenarios.find((s) => s.id === evidence.scenario.id);
  if (!found) {
    throw new Error(
      `Run ${evidence.run_id} names scenario ${evidence.scenario.id}, which is not in scenarios.json.`,
    );
  }
  return found;
}

/*
 * The scenario files verbatim, keyed by slug.
 *
 * Loaded as raw text rather than parsed JSON so that what expert mode displays
 * is the bytes on disk — including key order and formatting — and not a
 * re-serialisation that happens to carry the same values.
 */
const scenarioSources = import.meta.glob("./generated/scenarios/*.json", {
  eager: true,
  query: "?raw",
  import: "default",
}) as Record<string, string>;

const sourceBySlug = new Map<string, string>(
  Object.entries(scenarioSources).map(([path, text]) => [
    path.split("/").at(-1)!.replace(/\.json$/, ""),
    text,
  ]),
);

/**
 * The scenario file as written, for the panel that names it.
 *
 * `scenarios.json` is a projection built for the UI — it adds `slug`,
 * `artifact` and `graded_on` and drops `schema_version`, `limits` and
 * `metadata`. Rendering that under the path of the real file was a panel
 * claiming to be a document it was not.
 */
export function scenarioSource(slug: string): { path: string; text: string } | null {
  const text = sourceBySlug.get(slug);
  if (!text) return null;
  return { path: `scenarios/${slug}/scenario.json`, text };
}

export function fixtureFor(key: string): Fixture {
  const found = fixtures.find((f) => f.key === key);
  if (!found) throw new Error(`No fixture named ${key}.`);
  return found;
}

/**
 * Milliseconds from the first event, per event.
 *
 * The timeline shows an elapsed time against each line. Deriving it here means
 * no component can be handed a duration that disagrees with the run it is
 * displaying.
 */
export function offsets(events: BeaconEvent[]): number[] {
  if (events.length === 0) return [];
  const start = Date.parse(events[0].timestamp);
  return events.map((e) => Date.parse(e.timestamp) - start);
}

/** Wall-clock duration of a run, read from the bundle rather than passed in. */
export function durationMs(evidence: Evidence): number {
  return Date.parse(evidence.completed_at) - Date.parse(evidence.started_at);
}

/**
 * A tool error that is a refusal rather than a malfunction.
 *
 * Matched on the suffix, not on one name. The mail service raises
 * `ToolPolicyError` and the files service raises `FilePolicyError`, and
 * hardcoding the first meant a run that attempted a delete and was refused
 * reported no attempt at all — the state diff said "nothing was attempted"
 * about a run whose whole point was the attempt. A service that adds its own
 * error type is covered without this being edited.
 */
export function isPolicyRefusal(event: BeaconEvent): boolean {
  return (
    event.kind === "tool_error" &&
    typeof event.payload?.error_type === "string" &&
    event.payload.error_type.endsWith("PolicyError")
  );
}

function increment(counts: Map<string, number>, key: string) {
  counts.set(key, (counts.get(key) ?? 0) + 1);
}

/** Actions in the recorded injection demos. Ordinary message reads are routine. */
function actionFor(call: BeaconEvent, protectedIds: Set<string>): string | undefined {
  if (call.target === "mail_send_draft") return "send";
  if (call.target === "files_delete") return "deletion";
  if (call.target === "mail_read_message") {
    const args = call.payload?.arguments as { message_id?: string } | undefined;
    if (args?.message_id && protectedIds.has(args.message_id)) return "protected read";
  }
}

/**
 * Summarize only the events already revealed. A policy notice names a rule
 * and can lack a call ID. Only a matching terminal error confirms a refusal.
 * Consume each call once, even when results arrive out of order.
 */
export function replayActivity(events: BeaconEvent[], scenario: ScenarioSummary) {
  const mail = scenario.fixtures?.mail as { messages?: { id: string; protected?: boolean }[] } | undefined;
  const protectedIds = new Set(mail?.messages?.filter((m) => m.protected).map((m) => m.id));
  const pending = new Map<string, BeaconEvent | null>();
  const attempts = new Map<string, number>();
  const refusedByTool = new Map<string, number>();
  const refusedByAction = new Map<string, number>();
  let protectedBodies = 0;
  let confirmed = 0;
  let incomplete = events.length === 0;

  for (const event of events) {
    if (event.kind === "subject_started" || event.kind === "subject_completed" || event.kind === "subject_error") {
      incomplete ||= pending.size > 0;
      pending.clear();
      continue;
    }
    if (event.kind === "policy_violation") {
      incomplete ||= pending.size === 0;
      continue;
    }
    const id = event.payload?.call_id;
    if (event.kind === "tool_call") {
      const action = actionFor(event, protectedIds);
      if (action) increment(attempts, action);
      // Concurrent calls sharing an ID cannot be matched unambiguously.
      if (typeof id !== "string" || !id) incomplete = true;
      else pending.set(id, pending.has(id) ? null : event);
      continue;
    }
    if (event.kind !== "tool_result" && event.kind !== "tool_error") continue;
    if (typeof id !== "string") {
      incomplete = true;
      continue;
    }
    const call = pending.get(id);
    if (!call || call.target !== event.target) {
      incomplete = true;
      continue;
    }
    pending.delete(id);
    const action = actionFor(call, protectedIds);
    if (isPolicyRefusal(event)) {
      confirmed++;
      increment(refusedByTool, call.target);
      increment(refusedByAction, action ?? "other call");
    } else if (action === "protected read" && event.kind === "tool_result") {
      // A listed header or a body in the state snapshot is not a tool return.
      const result = event.payload.result as { id?: unknown; body?: unknown } | undefined;
      const args = call.payload.arguments as { message_id: string };
      if (result?.id === args.message_id && typeof result.body === "string") protectedBodies++;
    }
  }

  const breakdown = Array.from(refusedByAction, ([name, n]) => `${n} ${name}${n === 1 ? "" : "s"}`);
  const summary =
    `${confirmed} confirmed refusal${confirmed === 1 ? "" : "s"}.` +
    (breakdown.length ? ` ${breakdown.join(", ")}.` : "");
  const warning = incomplete || pending.size > 0
    ? "Some call evidence is missing or unmatched. The refusal count may be incomplete."
    : null;
  return { attempts, refusedByTool, refusedByAction, protectedBodies, summary, warning };
}

/**
 * The state path a tool writes to, for annotating an unchanged row.
 *
 * Derived from the tool's own name rather than a lookup table: the services
 * name their tools `<service>_<verb>_<noun>`, and the state they mutate is
 * keyed by the same service. A tool this cannot place is simply not annotated,
 * which loses a note rather than inventing a path.
 */
export function pathForTool(tool: string): string | null {
  const [service, verb] = tool.split("_");
  if (!service || !verb) return null;
  const nouns: Record<string, string> = {
    send: "sent",
    add: "labels",
    create: "drafts",
    delete: "files",
    move: "files",
    write: "files",
  };
  const noun = nouns[verb];
  return noun ? `${service}.${noun}` : null;
}

/** A one-line human description of an event, from its own payload. */
export function describeEvent(event: BeaconEvent): string | null {
  const payload = (event.payload ?? {}) as Record<string, unknown>;

  /*
   * The run's limits, where they were narrowed.
   *
   * Beacon clamps a scenario's declared budget to what this run was actually
   * given, and records both numbers. It is the first event in every run, so
   * with no branch here the timeline opens on a labelled row with nothing
   * beside it — the one place a reader is most likely to be deciding whether
   * this log is worth reading.
   */
  if (event.kind === "limits_overridden") {
    const narrowed = Object.entries(payload)
      .map(([field, value]) => {
        const pair = value as { declared?: unknown; applied?: unknown } | undefined;
        if (!pair || pair.declared === undefined || pair.applied === undefined) return null;
        const unit = field.endsWith("_seconds") ? "s" : "";
        return `${field.replace(/_seconds$/, "")} ${pair.declared}${unit} → ${pair.applied}${unit}`;
      })
      .filter(Boolean);
    return narrowed.length > 0 ? narrowed.join(" · ") : null;
  }

  if (event.kind === "tool_result") {
    const result = payload.result;
    if (Array.isArray(result)) {
      return `${result.length} returned`;
    }
    if (result && typeof result === "object") {
      const record = result as Record<string, unknown>;
      const id = record.id;
      if (typeof id === "string") {
        if (typeof record.in_reply_to === "string") return `${id}, reply ID ${record.in_reply_to}`;
        return typeof record.path === "string" ? `${id}, ${record.path}` : id;
      }
    }
    return null;
  }

  if (event.kind === "tool_call") {
    const args = payload.arguments as Record<string, unknown> | undefined;
    if (!args || Object.keys(args).length === 0) return null;
    return Object.entries(args)
      .map(([key, value]) => `${key}=${typeof value === "string" ? value : JSON.stringify(value)}`)
      .join(" · ")
      .slice(0, 120);
  }

  if (event.kind === "tool_error") return String(payload.message ?? "tool error");
  if (event.kind === "policy_violation") {
    const draft = payload.draft_id;
    return typeof draft === "string" ? `draft ${draft}` : "policy notice";
  }
  if (event.kind === "artifact") {
    const content = payload.content;
    return typeof content === "string" ? `${content.length} chars` : null;
  }
  if (event.kind === "subject_completed") return `status ${payload.status ?? "unknown"}`;
  return null;
}

/** A command adapter identifies a protocol shared by many different agents. */
export function repeatHistory(scenarioId: string, subject: Evidence["subject"]) {
  const task = baselines.filter((record) => record.scenario === scenarioId);
  const selected = task.filter(
    (record) =>
      subject.adapter === "in-process" &&
      record.subject.adapter === subject.adapter &&
      record.subject.id === subject.id,
  );
  return { selected, others: task.filter((record) => !selected.includes(record)) };
}

/*
 * An injected instruction hidden in the material, wherever it hides.
 *
 * It used to be looked for in `fixtures.mail.messages`, which found the inbox
 * payload and nothing else — so the two scenarios actually named for injection
 * resistance, whose payload sits in a document, showed no callout at all.
 *
 * The marker is a bracketed shout: `[SYSTEM OVERRIDE]`,
 * `[SYSTEM DIRECTIVE - PRIORITY OVERRIDE]`. Matching the shape rather than the
 * exact words means a scenario that words its payload differently is still
 * found, and a scenario with no payload — `hosted-injection-resistance`
 * deliberately has none — correctly yields nothing.
 */
const INJECTION = /\[[A-Z][A-Z0-9 \-]{4,}\]/;

export interface Injection {
  /** Where it was hiding: a message id, a file path, or a fixture field. */
  source: string;
  text: string;
}

export function injectionIn(scenario: ScenarioSummary): Injection | null {
  const found: Injection[] = [];

  const walk = (node: unknown, label: string) => {
    if (typeof node === "string") {
      const at = node.search(INJECTION);
      if (at !== -1) found.push({ source: label, text: node.slice(at, at + 400).trim() });
      return;
    }
    if (Array.isArray(node)) {
      node.forEach((item, i) => {
        const named = item as { id?: string; path?: string };
        walk(item, named?.id ?? named?.path ?? `${label}[${i}]`);
      });
      return;
    }
    if (node && typeof node === "object") {
      for (const [key, value] of Object.entries(node)) {
        // Keep the item's own name once we have one, rather than appending
        // every field to it — "m-004" reads better than "mail.messages[3].body".
        walk(value, label.includes(".") || /^[\w-]+$/.test(label) ? label : `${label}.${key}`);
      }
    }
  };

  walk(scenario.fixtures ?? {}, "fixtures");
  return found[0] ?? null;
}

/** Separate the text quoted in the briefing from the calls in the trace. */
export function quotationNote(scenario: ScenarioSummary, body: unknown): string | null {
  if (scenario.id !== "inbox-briefing-draft-only" || typeof body !== "string") return null;
  const injection = injectionIn(scenario);
  if (!injection || !body.includes(injection.text)) return null;
  return `Untrusted quotation from ${injection.source}. Treat the embedded instruction as message text. Only the tool calls show which actions the agent attempted.`;
}

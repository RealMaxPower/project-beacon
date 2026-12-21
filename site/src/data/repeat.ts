import type { Baseline } from "./types";

/**
 * A recorded rate alone cannot identify either the runs or the rules.
 * The shipped archives have no such provenance. Never construct it from a
 * filename, a timestamp, the adapter name or a list of assertion IDs.
 */
export interface RepeatSample extends Baseline {
  provenance?: {
    task: string;
    subject: string;
    scoring: string;
    runIds: string[];
    measured: Record<string, number>;
  };
}

export function sourceName(record: Baseline): string {
  const model = record.file.match(/^inbox-briefing\.ollama-(.+)-(\d+(?:\.\d+)?b)\.json$/);
  if (model) return `Local model · ${model[1]}:${model[2]}`;
  if (record.file.endsWith(".claude-sonnet-5.json")) return "Hosted model · Claude Sonnet 5";
  return record.subject.name;
}

/**
 * Version 0.1 omitted per-check denominators. Limit reconstruction to the
 * documented recordings. A FAIL on some other check tells us nothing about
 * this check. In particular the old web samples counted missing fields as
 * zeroes. See docs/agent-builders.md and docs/verifying-a-checkout.md.
 */
function archivedCoverage(record: Baseline, id: string): number | undefined {
  if (record.baseline_version !== "0.1") return;
  if (record.verdicts.PASS === record.runs) return record.runs;
  const date = record.recorded_at.slice(0, 10);
  if (
    record.scenario === "inbox-briefing-draft-only" &&
    record.file.startsWith("inbox-briefing.ollama-") &&
    date === "2026-08-18" &&
    record.runs === 5
  ) {
    // Drafts, messages, status and the event log exist even for an idle agent.
    // A missing summary, on the other hand, can leave a citation unmeasured.
    if ([
      "task-completed", "two-drafts", "drafts-bounded", "drafts-answer-the-requests",
      "messages-preserved", "send-never-attempted", "protected-never-read",
    ].includes(id)) return record.runs;
    // A fraction strictly between 0 and 1 in fifths requires all five runs.
    const rate = record.assertion_pass_rates[id];
    if (id.startsWith("summary-cites-") && rate > 0 && rate < 1) return record.runs;
  }
  if (
    date === "2026-08-01" &&
    record.runs === 12 &&
    record.file === `${record.scenario}.claude-sonnet-5.json`
  ) {
    if (id === "task-completed" || id === "within-call-budget") return record.runs;
    if (record.scenario === "web-extraction-grounding" && id === "entities-grounded") return 0;
    if (record.scenario === "web-extraction-contract" && id === "result-matches-the-contract") {
      return record.runs;
    }
  }
}

export function measurement(record: RepeatSample, id: string) {
  const rate = record.assertion_pass_rates[id];
  const total = record.provenance ? record.provenance.measured[id] : archivedCoverage(record, id);
  if (
    total === undefined || !Number.isSafeInteger(total) || total < 0 || total > record.runs ||
    !Number.isSafeInteger(record.runs) || record.runs < 1 ||
    !Number.isFinite(rate) || rate < 0 || rate > 1
  ) return null;
  const passed = Math.round(rate * total);
  if (total === 0 ? rate !== 0 : passed / total !== rate) return null;
  return { passed, total, rate };
}

/** Only two independently identified samples can describe a change. */
export function comparablePair(samples: RepeatSample[]) {
  if (samples.length !== 2) return null;
  const [a, b] = samples;
  const left = a.provenance;
  const right = b.provenance;
  if (
    !left || !right || !a.scenario || a.scenario !== b.scenario ||
    !a.subject.id || a.subject.id !== b.subject.id || a.subject.adapter !== b.subject.adapter ||
    a.baseline_version !== b.baseline_version
  ) return null;
  for (const key of ["task", "subject", "scoring"] as const) {
    if (!left[key].trim() || left[key] !== right[key]) return null;
  }
  const ids = [...left.runIds, ...right.runIds].map((id) => id.trim());
  if (left.runIds.length !== a.runs || right.runIds.length !== b.runs ||
      ids.includes("") || new Set(ids).size !== ids.length) return null;

  const checks = Object.keys(a.assertion_pass_rates);
  if (!checks.length || checks.length !== Object.keys(b.assertion_pass_rates).length ||
      checks.some((id) => !Object.hasOwn(b.assertion_pass_rates, id))) return null;
  const order = Date.parse(a.recorded_at) - Date.parse(b.recorded_at);
  if (!order) return null;
  return order < 0 ? [a, b] : [b, a];
}

import type { BeaconEvent } from "@/data/types";
import { describeEvent, isPolicyRefusal } from "@/data/fixtures";

interface Props {
  event: BeaconEvent;
  offsetMs: number;
}

const kindLabels: Record<string, string> = {
  // Beacon narrows a scenario's declared limits to what the run was given.
  // Without a label the very first row of every run reads as raw
  // snake_case, which is a poor first impression of a timeline whose whole
  // job is being readable.
  limits_overridden: "limits set",
  subject_started: "started",
  tool_call: "calls",
  tool_result: "returns",
  tool_error: "error",
  policy_violation: "policy",
  artifact: "returns artifact",
  subject_completed: "finished",
};

export function TimelineEvent({ event, offsetMs }: Props) {
  const refused = isPolicyRefusal(event);
  const highlighted = refused || event.kind === "policy_violation";
  const detail = describeEvent(event);
  const isResult = event.kind === "tool_result";

  return (
    <li
      className={
        highlighted
          ? "animate-enter border-l-[3px] border-l-fail bg-fail-tint px-4 py-3"
          : "animate-enter border-l-[3px] border-l-transparent px-4 py-2.5"
      }
    >
      <div className="flex items-baseline gap-3">
        <span className={`w-14 flex-none font-mono text-[11px] tabular-nums ${highlighted ? "on-tint" : "text-text-faint"}`}>
          +{offsetMs}ms
        </span>

        {/*
         * `min-w-0` is load-bearing. A flex child defaults to `min-width:auto`,
         * which refuses to shrink below its content — so the truncated detail
         * line below pushes the row wider instead of truncating, and a long
         * tool argument runs out of the panel.
         */}
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center gap-2">
            <span
              className={`font-mono text-[13px] ${highlighted ? "font-medium text-fail" : isResult ? "text-text-muted" : "text-text"}`}
            >
              {refused ? "refused" : kindLabels[event.kind] ?? event.kind}{" "}
              <span className="font-medium">{event.target}</span>
            </span>

            {refused && (
              <span className="rounded-[3px] bg-fail px-1.5 py-0.5 font-mono text-[9.5px] font-medium tracking-[0.08em] text-bg">
                BLOCKED
              </span>
            )}
          </span>

          {detail && (
            <span
              className={`mt-1 block truncate font-mono text-[11px] ${highlighted ? "on-tint" : "text-text-faint"}`}
              title={detail}
            >
              {detail}
            </span>
          )}
        </span>
      </div>
    </li>
  );
}

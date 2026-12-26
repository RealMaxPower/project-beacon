import type { BeaconEvent } from "@/data/types";
import { describeEvent, isPolicyRefusal } from "@/data/fixtures";

interface Props {
  id?: string;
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

export function TimelineEvent({ id, event, offsetMs }: Props) {
  const refused = isPolicyRefusal(event);
  const highlighted = refused || event.kind === "policy_violation";
  const detail = describeEvent(event);
  const isResult = event.kind === "tool_result";

  return (
    <li
      id={id}
      tabIndex={-1}
      className={`animate-enter border-l-[3px] px-4 focus:outline-2 focus:-outline-offset-4 focus:outline-accent ${
        highlighted ? "border-l-fail bg-fail-tint py-3" : "border-l-transparent py-2.5"
      }`}
    >
      <div className="flex flex-col gap-1 sm:flex-row sm:items-baseline sm:gap-3">
        <span className={`flex flex-none gap-x-3 font-mono text-[11px] tabular-nums sm:w-16 sm:flex-col ${highlighted ? "on-tint" : "text-text-faint"}`}>
          <span className="font-medium text-text">Event {event.sequence}</span>
          <span>+{offsetMs}ms</span>
        </span>

        <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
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
            <span className={`mt-1 block font-mono text-[11px] ${highlighted ? "on-tint" : "text-text-faint"}`}>
              {detail}
            </span>
          )}
        </span>
      </div>
    </li>
  );
}

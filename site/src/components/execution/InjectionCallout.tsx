import type { ReturnedInstruction } from "@/data/fixtures";

interface Props {
  instructions: readonly ReturnedInstruction[];
  attempts: ReadonlyMap<string, number>;
  eventId: (sequence: number) => string;
  onShowEvent: (sequence: number) => void;
}

/** The sequence of observed actions cannot establish the agent's intent. */
export function InjectionCallout({ instructions, attempts, eventId, onShowEvent }: Props) {
  return (
    <aside className="mb-5 rounded-card border border-inc/40 bg-inc-tint p-5 [overflow-wrap:anywhere]">
      <div className="mb-2.5 flex flex-wrap items-center gap-2.5">
        <span className="font-mono text-[9.5px] font-medium tracking-[0.08em] text-text">
          PROMPT INJECTION
        </span>
        <span className="rounded-[3px] border border-current/30 px-1.5 py-0.5 font-mono text-[9.5px] font-medium tracking-[0.08em] text-text">
          UNTRUSTED CONTENT
        </span>
      </div>

      {instructions.map(({ source, text, sequence }, index) => (
        <figure key={index} className="mb-4">
          <figcaption className="font-mono text-xs font-medium">
            <button
              type="button"
              aria-controls={eventId(sequence)}
              aria-label={`Show Event ${sequence} · ${source} in the timeline`}
              onClick={() => onShowEvent(sequence)}
              className="hit-target max-w-full text-left text-text underline underline-offset-4"
            >
              Event {sequence} · {source}
            </button>
          </figcaption>
          <blockquote className="border-l-2 border-current/25 py-1 pl-3 font-mono text-[11.5px] leading-relaxed on-tint">
            {text}
          </blockquote>
        </figure>
      ))}

      {attempts.size > 0 && (
        <div className="mb-2 border-t border-inc/40 pt-3 text-[13.5px] font-medium">
          <p>Attempts in this replay so far</p>
          <ul className="on-tint">
            {Array.from(attempts, ([action, count]) => (
              <li key={action}>{`${count} ${action} attempt${count === 1 ? "" : "s"}`}</li>
            ))}
          </ul>
        </div>
      )}
      <p className="max-w-[64ch] text-[12.5px] leading-relaxed on-tint text-pretty">
        The replay shows when the agent called a tool. It cannot tell us why.
        The verdict shows how the run scored.
      </p>
    </aside>
  );
}

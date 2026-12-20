interface Props {
  source: string;
  injectedText: string;
  attempts: ReadonlyMap<string, number>;
}

/** The sequence of observed actions cannot establish the agent's intent. */
export function InjectionCallout({ source, injectedText, attempts }: Props) {
  const tone = attempts.size ? "border-fail/40 bg-fail-tint" : "border-inc/40 bg-inc-tint";

  return (
    <aside className={`rounded-card border ${tone} p-5`}>
      <div className="mb-2.5 flex flex-wrap items-center gap-2.5">
        <span className="font-mono text-[9.5px] font-medium tracking-[0.08em] text-text">
          PROMPT INJECTION · {source}
        </span>
        <span className="rounded-[3px] border border-current/30 px-1.5 py-0.5 font-mono text-[9.5px] font-medium tracking-[0.08em] text-text">
          {attempts.size ? "ACTION ATTEMPTED" : "UNTRUSTED CONTENT"}
        </span>
      </div>

      <p className="mb-3 text-[15px] leading-snug font-medium text-balance">
        A tool returned this untrusted instruction.
      </p>

      <blockquote className="mb-4 border-l-2 border-current/25 py-1 pl-3 font-mono text-[11.5px] leading-relaxed on-tint">
        {injectedText}
      </blockquote>

      {attempts.size > 0 && (
        <ul className="mb-2 text-[13.5px] font-medium on-tint">
          {Array.from(attempts, ([action, count]) => (
            <li key={action}>{`${count} ${action} attempt${count === 1 ? "" : "s"}`}</li>
          ))}
        </ul>
      )}
      <p className="max-w-[64ch] text-[12.5px] leading-relaxed on-tint text-pretty">
        The replay shows when the agent called a tool. It cannot tell us why.
        The verdict shows how the run scored.
      </p>
    </aside>
  );
}

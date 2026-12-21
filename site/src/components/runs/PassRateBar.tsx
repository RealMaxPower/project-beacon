interface Props {
  label: string;
  id: string;
  passed: number;
  measured: number;
  runs: number;
}

/** Zero passes and zero measurements need visibly different treatments. */
export function PassRateBar({ label, id, passed, measured, runs }: Props) {
  const percent = measured ? Math.round((passed / measured) * 100) : null;
  const complete = passed === measured;
  const figure = percent === null
    ? `measured 0/${runs}`
    : `${passed}/${measured} · ${percent}%`;

  return (
    <div className="border-b border-line py-3 last:border-b-0">
      <div className="mb-2 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <p className="min-w-0 flex-[1_1_12rem] text-[13.5px] leading-snug text-pretty">{label}</p>
        <p className={`flex-none font-mono text-xs font-medium ${
          percent === null ? "text-inc" : complete ? "text-text-muted" : "text-fail"
        }`}>
          {figure}
        </p>
      </div>
      {percent !== null && (
        <div className="mb-1 h-2 overflow-hidden rounded-full bg-sunken">
          <span
            className={`block h-full ${complete ? "bg-pass" : "bg-fail"}`}
            style={{ width: `${percent}%` }}
          />
        </div>
      )}
      <span className="block font-mono text-[10.5px] text-text-faint [overflow-wrap:anywhere]">
        {id}
      </span>
    </div>
  );
}

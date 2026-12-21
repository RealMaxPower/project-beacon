import { measurement, type RepeatSample } from "@/data/repeat";

interface Props {
  assertionId: string;
  earlier: RepeatSample;
  later: RepeatSample;
}

/** Descriptive rates only. The archive does not contain a significance test. */
export function RegressionCard({ assertionId, earlier, later }: Props) {
  const first = measurement(earlier, assertionId);
  const second = measurement(later, assertionId);
  if (!first?.total || !second?.total) {
    return <p>{assertionId} · Comparison unavailable. Both samples need measured results.</p>;
  }
  const points = (second.rate - first.rate) * 100;
  return (
    <article className="rounded-card border border-line bg-surface p-4">
      <h4 className="font-mono text-sm">{assertionId}</h4>
      <p>
        {earlier.recorded_at.slice(0, 10)} · {first.passed}/{first.total} measured runs
      </p>
      <p>
        {later.recorded_at.slice(0, 10)} · {second.passed}/{second.total} measured runs
      </p>
      <p className="font-medium">
        Pass rate difference · {points > 0 ? "+" : ""}{Number(points.toFixed(2))} percentage points
      </p>
    </article>
  );
}

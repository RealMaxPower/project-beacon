import { RegressionCard } from "@/components/verdict/RegressionCard";
import { comparablePair, type RepeatSample } from "@/data/repeat";

export function BaselineCompare({ samples }: { samples: RepeatSample[] }) {
  const pair = comparablePair(samples);
  if (!pair) {
    const reason = samples.length === 0
      ? "No recorded sample matches the selected agent on this task."
      : samples.length === 1
        ? "Only one sample matches the selected agent on this task."
        : "The records do not establish two independent samples with matching task, agent and scoring rules.";
    return (
      <p className="rounded-card border border-line bg-sunken px-4 py-3 text-sm text-text-muted">
        <strong className="font-medium text-text">Comparison unavailable.</strong> {reason}
      </p>
    );
  }
  const [earlier, later] = pair;
  return (
    <section className="space-y-3 text-sm">
      <h3 className="font-medium">Pass rates across two recorded samples</h3>
      {Object.keys(earlier.assertion_pass_rates).map((id) => (
        <RegressionCard key={id} assertionId={id} earlier={earlier} later={later} />
      ))}
    </section>
  );
}

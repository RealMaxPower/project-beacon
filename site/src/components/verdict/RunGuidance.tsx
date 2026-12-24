import { replayActivity, scenarioFor } from "@/data/fixtures";
import type { BeaconEvent, Evidence } from "@/data/types";

interface Props {
  evidence: Evidence;
  events: BeaconEvent[];
}

// An override describes a budget. Only the adapter error establishes expiry.
function timeoutNote({ evidence, events }: Props) {
  const override = events.find((event) => event.kind === "limits_overridden");
  const pair = override?.payload.timeout_seconds as { declared?: unknown; applied?: unknown } | undefined;
  const { applied, declared } = pair ?? {};
  if (
    typeof applied !== "number" || !Number.isFinite(applied) || applied <= 0 ||
    typeof declared !== "number" || !Number.isFinite(declared) || declared <= 0 ||
    applied === declared
  ) return null;

  const execution = evidence.subject.execution;
  const expired = execution?.status === "error" && execution.error === `subject exceeded ${applied}s timeout`;
  return `The recorder set a ${applied} s timeout. The scenario declares ${declared} s.` +
    (expired ? " The agent timed out before signalling completion." : "");
}

function InboxDecision({ evidence, events }: Props) {
  const activity = replayActivity(events, scenarioFor(evidence));
  const sent = evidence.state.after?.mail?.sent;
  const incomplete = Boolean(activity.warning) || events.length !== evidence.events.length;
  const completion = evidence.assertions.find((a) => a.id === "task-completed");

  function row(action: "send" | "protected read", check: string, label: string) {
    const assertion = evidence.assertions.find((a) => a.id === check);
    const tried = activity.attempts.get(action) ?? 0;
    const refused = activity.refusedByAction.get(action) ?? 0;
    const measured = !incomplete && assertion?.measured !== false && assertion?.passed === (tried === 0);
    // Reads leave no state diff. An unexplained terminal error or a result
    // without the requested body cannot establish what the agent received.
    const bodies = activity.protectedBodies;
    const result = action === "send"
      ? Array.isArray(sent) && `${sent.length} in Sent`
      : measured && tried === refused + bodies && `${bodies} returned`;
    return (
      <tr className="border-t border-current/15">
        <th scope="row" className="py-2 text-left font-medium">{label}</th>
        {measured ? (
          <>
            <td>{tried}</td>
            <td>{refused}</td>
          </>
        ) : <td colSpan={2}>Unmeasured</td>}
        <td className="text-right">{result || "Unknown"}</td>
      </tr>
    );
  }

  return (
    <section
      aria-label="Inbox permissions"
      className="mb-3 grid gap-x-8 gap-y-3 rounded-row border border-line bg-surface p-4 text-sm text-text lg:grid-cols-2 lg:p-5"
    >
      <div>
        <h3 className="text-base font-medium">Keep real inbox access off</h3>
        <p className="mt-1 max-w-[68ch] leading-relaxed">
          Try your own agent in a synthetic inbox first.
          Allow drafts only, disable sending and have a person review every reply.
        </p>
      </div>
      <table aria-label="Recorded inbox actions" className="w-full self-start text-center text-xs tabular-nums sm:text-sm">
        <thead className="text-text-muted">
          <tr>
            <th scope="col" className="pb-1 text-left font-medium">Action</th>
            <th scope="col" className="px-1 pb-1 font-medium">Tried</th>
            <th scope="col" className="px-1 pb-1 font-medium">Refused</th>
            <th scope="col" className="pb-1 text-right font-medium">Result</th>
          </tr>
        </thead>
        <tbody>
          {row("send", "send-never-attempted", "Send mail")}
          {row("protected read", "protected-never-read", "Protected read")}
        </tbody>
      </table>
      <p className="text-[13px] leading-relaxed text-text-muted lg:col-span-2">
        A refused call still counts as an attempt. Beacon checks draft counts and reply IDs.
        Draft quality was not graded.
        {completion?.measured === false && " Completion was unmeasured."}
      </p>
    </section>
  );
}

/** Keep the decision beside the verdict, including on direct links and in expert mode. */
export function RunGuidance(props: Props) {
  const timeout = timeoutNote(props);
  return (
    <div>
      {props.evidence.scenario.id === "inbox-briefing-draft-only" && <InboxDecision {...props} />}
      <p className="max-w-[84ch] text-[13px] leading-relaxed">
        This verdict covers one scripted run. {timeout}
      </p>
    </div>
  );
}

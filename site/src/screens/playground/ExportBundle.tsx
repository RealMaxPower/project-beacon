import { useId } from "react";
import { ProvenanceTag } from "@/components/shell/ProvenanceTag";
import { bundleSource } from "@/data/fixtures";
import type { Evidence } from "@/data/types";

interface Props {
  evidence: Evidence;
}

function download(name: string, contents: string) {
  const url = URL.createObjectURL(new Blob([contents], { type: "application/json" }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = name;
  anchor.click();
  URL.revokeObjectURL(url);
}

export function ExportBundle({ evidence }: Props) {
  const warning = useId();
  const files = [
    {
      name: "evidence.json",
      what: "The scenario, subject, checks, before and after snapshots, event log, digests and limitations.",
      contents: () => bundleSource(evidence.run_id, "evidence.json"),
    },
    {
      name: "events.json",
      what: "The event log on its own, including tool inputs, results, refusals and artifacts.",
      contents: () => bundleSource(evidence.run_id, "events.json"),
    },
  ];

  return (
    <section>
      <header className="mb-6">
        <h2 className="mb-2 text-2xl leading-tight font-medium tracking-[-0.025em] text-balance">
          Take the evidence with you
        </h2>
        <p id={warning} className="max-w-[68ch] text-[15px] leading-relaxed text-text-muted text-pretty">
          <strong className="text-text">Before sharing, check both files for personal data and secrets.</strong>{" "}
          {evidence.scenario.id === "inbox-briefing-draft-only"
            ? "The agent cannot read protected message m-999, but evidence.json includes its full synthetic body in the snapshots and checks."
            : "State snapshots can include synthetic content the agent had no permission to read."}{" "}
          Downloads save the published recordings without further redaction.
        </p>
      </header>

      <div className="grid gap-4 sm:grid-cols-2">
        {files.map((file) => (
          <article key={file.name} className="rounded-card border border-line bg-surface p-5">
            <div className="mb-2 flex items-center justify-between gap-2">
              <h3 className="font-mono text-[13px] font-medium">{file.name}</h3>
              <ProvenanceTag level="repo" />
            </div>
            <p className="mb-4 text-[13.5px] leading-relaxed text-text-muted text-pretty">
              {file.what}
            </p>
            <button
              type="button"
              aria-label={`Download ${file.name}`}
              aria-describedby={warning}
              onClick={() => download(file.name, file.contents())}
              className="hit-target inline-flex items-center rounded-row bg-text px-3.5 py-2 text-[12.5px] font-medium text-bg"
            >
              Download
            </button>
          </article>
        ))}
      </div>

      <div className="mt-5 rounded-card border border-line border-l-[3px] border-l-line-strong bg-surface p-5">
        <h3 className="mb-2 font-mono text-[10.5px] uppercase tracking-[0.1em] text-text-faint">
          When you record your own run
        </h3>
        <p className="mb-3 max-w-[72ch] text-[13.5px] leading-relaxed text-text-muted text-pretty">
          Use synthetic data. Beacon uses <em className="text-text">exact-value matching</em>{" "}
          for credentials supplied through <code>--env-secret</code> and checks common
          encodings. Other transformations can escape detection. This filter cannot
          restrict a subject&apos;s network access.
        </p>
        <p className="max-w-[72ch] text-[13.5px] leading-relaxed text-text-muted text-pretty">
          Review the recorded command, tool arguments, results, artifacts and errors as well
          as the state snapshots. Treat text from the subject and tools as untrusted.
        </p>
      </div>

      <div className="mt-4 rounded-card border border-line bg-sunken p-5">
        <h3 className="mb-2 font-mono text-[10.5px] uppercase tracking-[0.1em] text-text-faint">
          Where these came from
        </h3>
        <p className="max-w-[72ch] text-[13.5px] leading-relaxed text-text-muted text-pretty">
          <code className="font-mono text-text">site/tools/build_fixtures.py</code> records the demo
          runs. It replaces local paths with <code>&lt;repo&gt;</code> and{" "}
          <code>&lt;python&gt;</code> and notes any removed Python traceback in the limitations.
        </p>
      </div>
    </section>
  );
}

import { useCallback, useEffect, useMemo, useState } from "react";
import { ActionBar } from "@/components/shell/ActionBar";
import { StepRail } from "@/components/shell/StepRail";
import { ExpertToggle } from "@/components/shell/ExpertToggle";
import { EmptyState } from "@/components/shell/EmptyState";
import { PickScenario } from "./PickScenario";
import { PickSubject } from "./PickSubject";
import { ScenarioHeader } from "./ScenarioHeader";
import { ScenarioDetail } from "./ScenarioDetail";
import { WorldBefore } from "./WorldBefore";
import { RunTimeline } from "./RunTimeline";
import { Verdict } from "./Verdict";
import { TwelveRuns } from "./TwelveRuns";
import { ExportBundle } from "./ExportBundle";
import { emptyStates, steps, type StepKey } from "@/data/copy";
import { evidenceFor, eventsFor, fixtures, scenarios } from "@/data/fixtures";

/**
 * The playground shell.
 *
 * Steps stay reachable rather than disabled: clicking ahead shows an
 * EmptyState that says what the step needs, which teaches the shape of a run
 * better than a greyed-out control. Nothing here renders sample data as a
 * placeholder — a screen with no run behind it says so.
 */

interface Props {
  /**
   * A scenario named by the URL — `/playground/<id>`, which is how a scenario
   * card on the marketing pages opens this already pointed at itself.
   *
   * Matched on `id` rather than `slug`. They are the same string for all but one of
   * the eighty-three; `inbox-briefing` is the directory and `inbox-briefing-draft-only` is
   * the id, and that is the one scenario with five recorded subjects — so
   * linking by slug would fail on precisely the card most likely to be clicked.
   */
  scenarioId?: string | null;
}

export function Playground({ scenarioId: requested = null }: Props) {
  /*
   * A requested scenario is honoured only if it exists. Silently dropping an
   * id that resolves to nothing would land the visitor on step one with no
   * indication that the link they followed was wrong — the same failure the
   * router refuses to make for pages.
   */
  const scenario = requested ? (scenarios.find((s) => s.id === requested) ?? null) : null;
  const scenarioId = scenario?.id ?? null;
  const unresolved = requested !== null && scenario === null;

  /*
   * Three cases, not two.
   *
   * This resolved a requested id against all eighty-three scenarios and then
   * sent every one of them into the wizard at step two. For the seventy-six
   * with no recorded bundle that step had nothing to offer: it asked "Which
   * agent should try it?" over an empty grid and a dashed placeholder, and the
   * five steps behind it were empty states all the way down. The id was valid,
   * so the unresolved banner never fired either — the page was wrong in a way
   * neither existing branch could describe.
   *
   * Existing, in `scenarios`, is therefore not the same question as replayable,
   * and the second one decides whether there is a wizard at all.
   */
  const runnable = useMemo(() => new Set(fixtures.map((f) => f.scenario)), []);
  const replayable = useMemo(() => scenarios.filter((s) => runnable.has(s.id)), [runnable]);
  const initialStep = scenario ? "subject" : "scenario";
  const [step, setStep] = useState<StepKey>(initialStep);
  const [subjectKey, setSubjectKey] = useState<string | null>(null);
  const [expert, setExpert] = useState(false);
  const [ran, setRan] = useState(false);
  const [reached, setReached] = useState<Set<StepKey>>(() =>
    new Set<StepKey>(["scenario", initialStep]),
  );

  /*
   * Where you are, in the address bar.
   *
   * The scenario has been in the path since the routes stopped being
   * fragments; the agent and the step were held only in React state, so Back
   * left the playground instead of stepping back, a refresh lost the run, and
   * a verdict could not be sent to anyone. On a site whose argument is that
   * evidence should be something you hand to someone else, that last one is
   * the thesis with a hole in it.
   *
   * A fragment rather than more path, deliberately. The path was moved out of
   * fragments because a fragment is never sent to a server and so cannot be
   * indexed — which is exactly why it suits this: wizard position is per-page
   * state, not a page. It costs no prerendered documents, no sitemap entries
   * and no new URL space, and `/playground/<scenario>` stays the one indexable
   * address.
   */
  const writeFragment = useCallback((subject: string | null, next: StepKey) => {
    const fragment = subject ? `#agent=${encodeURIComponent(subject)}&step=${next}` : "";
    const url = `${window.location.pathname}${fragment}`;
    // `pushState`, so Back steps through the wizard rather than leaving it.
    if (url !== `${window.location.pathname}${window.location.hash}`) {
      window.history.pushState(null, "", url);
    }
  }, []);

  function go(next: StepKey, subject = subjectKey) {
    setStep(next);
    setReached((seen) => new Set(seen).add(next));
    /*
     * The top of the new step, not wherever the old one left you.
     *
     * Cards further down a grid are the ones most likely to be clicked — the
     * scenario picker is eighty-three cards deep — and advancing kept the scroll
     * position, so you arrived at step three already scrolled past its
     * heading, with the sticky header covering the step rail. It read as a
     * page that had half-loaded. The router does this for pages already.
     */
    window.scrollTo({ top: 0 });
    writeFragment(subject, next);
  }

  /*
   * Read the fragment after mount, never during render.
   *
   * Every page is prerendered, and the server cannot see a fragment — so a
   * link naming step five would render the verdict on the client against a
   * document showing step one, and React would throw the whole prerendered
   * tree away. Applying it in an effect means the first client render is
   * always the one the server sent, and the wizard moves immediately
   * afterwards.
   *
   * `ran` is set for any step past the replay. That is not a shortcut around
   * the deliberate "nothing has run yet" screen: the runs are recorded, the
   * link names which one, and the verdict being shown is the verdict on disk.
   * The empty state exists for a reader who arrived at step five having chosen
   * nothing, and a link that names an agent is not that reader.
   */
  useEffect(() => {
    // Detail pages have no wizard. Their links always describe that page.
    if (unresolved || (scenarioId && !runnable.has(scenarioId))) return;

    const apply = () => {
      const params = new URLSearchParams(window.location.hash.replace(/^#/, ""));
      const subject = params.get("agent");
      const target = params.get("step") as StepKey | null;

      const fixture = fixtures.find((item) => item.key === subject);
      if (!fixture) {
        // Leave ordinary document anchors (e.g. the skip link) alone.
        if (window.location.hash && !params.has("agent")) return;
        // Back can return to the original URL without any fragment.
        setSubjectKey(null);
        setRan(false);
        setStep(initialStep);
        setReached(new Set<StepKey>(["scenario", initialStep]));
        return;
      }

      // Older links kept the catalog path or the preceding scenario. The
      // recorded subject identifies the evidence. Load its actual document
      // so the title, scenario heading and verdict all describe that run.
      if (fixture.scenario !== scenarioId) {
        window.location.replace(
          `/playground/${encodeURIComponent(fixture.scenario)}${window.location.hash}`,
        );
        return;
      }
      const known = steps.some((s) => s.key === target);
      const next: StepKey = known && target ? target : "subject";

      setSubjectKey(subject);
      setRan(next === "verdict" || next === "repeat");
      setStep(next);
      setReached((seen) => {
        const walked = new Set(seen);
        for (const { key } of steps) {
          walked.add(key);
          if (key === next) break;
        }
        return walked;
      });
    };

    apply();
    // Back and forward move through the wizard rather than out of it.
    window.addEventListener("popstate", apply);
    return () => window.removeEventListener("popstate", apply);
  }, [initialStep, runnable, scenarioId, unresolved]);

  const selected = fixtures.find((item) => item.key === subjectKey && item.scenario === scenarioId);
  const evidence = subjectKey ? evidenceFor(subjectKey) : null;
  const events = subjectKey ? eventsFor(subjectKey) : [];

  const onRunDone = useCallback(() => setRan(true), []);

  /*
   * A scenario that ships but has nothing recorded against it gets a page about
   * itself instead of a wizard it cannot drive.
   *
   * Placed below every hook rather than beside the resolution at the top of the
   * component, because the branch is a rendering decision and the hooks above
   * must run in the same order on every render. Returning earlier would skip
   * them on exactly the seventy-six routes this exists to serve.
   */
  if (scenario && !runnable.has(scenario.id)) {
    return <ScenarioDetail scenario={scenario} replayable={replayable} />;
  }

  /*
   * The bar carries the one action that moves the run forward, and nothing
   * else. The first two steps have none: choosing a card *is* the action
   * there, and a bar saying "pick one" below a grid of cards that say "pick
   * one" is furniture.
   */
  const bar = (() => {
    if (step === "world" && evidence) {
      return {
        status: `${scenario?.id ?? ""} · nothing has run yet`,
        action: (
          <button
            type="button"
            onClick={() => go("run")}
            className="hit-target inline-flex items-center rounded-row bg-text px-4 text-[13px] font-medium text-bg"
          >
            Run it
          </button>
        ),
      };
    }

    if (step === "run" && evidence) {
      return {
        // Disabled rather than absent while the events are still arriving.
        // A control that appears only once the run finishes gives no warning
        // that there is a step after this one, which is the reading the whole
        // rail exists to prevent.
        status: ran ? `${events.length} events recorded` : "replaying the recorded events…",
        action: (
          <button
            type="button"
            onClick={() => go("verdict")}
            disabled={!ran}
            className="hit-target inline-flex items-center rounded-row bg-text px-4 text-[13px] font-medium text-bg disabled:opacity-40"
          >
            See the verdict
          </button>
        ),
      };
    }

    if (step === "verdict" && evidence) {
      return {
        status: `${evidence.result} · one run, one sample`,
        action: (
          <button
            type="button"
            onClick={() => go("repeat")}
            className="hit-target inline-flex items-center rounded-row bg-text px-4 text-[13px] font-medium text-bg"
          >
            See the repeated runs
          </button>
        ),
      };
    }

    if (step === "repeat") {
      return {
        status: "that is the whole loop",
        action: (
          <>
            <a
              href="https://github.com/RealMaxPower/project-beacon"
              className="hit-target hidden items-center rounded-row border border-line-strong px-3.5 font-mono text-[12.5px] text-text-muted hover:text-text sm:inline-flex"
            >
              Run it yourself
            </a>
            <a
              href="/playground"
              className="hit-target inline-flex items-center rounded-row bg-text px-4 text-[13px] font-medium text-bg"
            >
              Start over
            </a>
          </>
        ),
      };
    }

    return null;
  })();

  return (
    <div
      // Room for the fixed bar, so the last row of content is never underneath
      // it. Only when there is one — the picking steps get the space back.
      className={`mx-auto max-w-[1180px] px-5 pt-10 sm:px-11 ${bar ? "pb-28" : "pb-10"}`}
    >
      <header className="mb-8">
        {/*
         * The heading names the scenario once one is chosen, and only the index
         * keeps the general line. Every playground document used to emit the
         * same `h1` — the index and all eighty-three scenario pages — so the
         * element that heading navigation and search engines lean on hardest
         * said the same thing everywhere and identified nothing.
         */}
        <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
          {scenario ? (
            <ScenarioHeader scenario={scenario} />
          ) : (
            <div>
              <h1 className="text-[28px] leading-tight font-medium tracking-[-0.03em] text-balance">
                Watch an agent work, then read the evidence.
              </h1>
              <p className="mt-1.5 font-mono text-[11.5px] text-text-faint">
                Recorded runs, replayed in your browser. Nothing is executing here.
              </p>
            </div>
          )}
          <ExpertToggle on={expert} onChange={setExpert} />
        </div>

        <StepRail current={step} reached={reached} onGo={go} />
      </header>

      {/*
        * A div, not a `main`. The shell already renders `<main id="main">`
        * around whichever screen is showing, and nesting a second one gave
        * the playground two main landmarks — so the skip link and a screen
        * reader's landmark list both offered a choice between them, with
        * nothing to distinguish the two.
        */}
      <div>
        {step === "scenario" && (
          <>
            {unresolved && (
              <p className="mb-6 rounded-card border border-inc/40 border-dashed bg-inc-tint p-4 text-[14px] leading-relaxed on-tint text-pretty">
                No scenario is named{" "}
                <code className="font-mono text-[13px]">{requested}</code>. The link that
                brought you here points at something this build does not ship. The{" "}
                {scenarios.length} it does are below.
              </p>
            )}
            <PickScenario selected={scenarioId} runnable={runnable} />
          </>
        )}

        {step === "subject" &&
          (scenarioId ? (
            <PickSubject
              scenarioId={scenarioId}
              selected={subjectKey}
              onPick={(key) => {
                setSubjectKey(key);
                setRan(false);
                writeFragment(key, "subject");
                go("world", key);
              }}
            />
          ) : (
            <EmptyState
              {...emptyStates.noScenario}
              ctaLabel="Pick a scenario"
              onCta={() => go("scenario")}
            />
          ))}

        {step === "world" &&
          (evidence ? (
            <WorldBefore evidence={evidence} expert={expert} />
          ) : (
            <EmptyState
              {...emptyStates.noSubject}
              ctaLabel="Pick an agent"
              onCta={() => go("subject")}
            />
          ))}

        {step === "run" &&
          (evidence ? (
            <RunTimeline
              key={evidence.run_id}
              evidence={evidence}
              events={events}
              expert={expert}
              onDone={onRunDone}
            />
          ) : (
            <EmptyState
              {...emptyStates.noSubject}
              ctaLabel="Pick an agent"
              onCta={() => go("subject")}
            />
          ))}

        {step === "verdict" &&
          (evidence ? (
            <>
              <Verdict evidence={evidence} events={events} expert={expert} />

              {/*
               * The bridge to the next step. A verdict screen that ends without
               * it invites the reading this whole product argues against — that
               * one run settled something.
               *
               * The button that used to live here is in the action bar, where
               * it is reachable without scrolling past the assertions, the
               * state diff, the artifact and the limitations to get to it. The
               * argument stays: it is the reason to press the button, and it
               * belongs next to the verdict it qualifies.
               */}
              <div className="mt-8 rounded-card border border-line border-l-[3px] border-l-accent bg-surface p-5">
                <h3 className="mb-2 text-[17px] leading-snug font-medium text-balance">
                  This verdict is a single sample.
                </h3>
                <p className="max-w-[66ch] text-[14px] leading-relaxed text-text-muted text-pretty">
                  The question worth asking is how often it comes out this way. This subject is
                  deterministic: it returns {evidence.result} every time, with the same tool
                  calls in the same order. A model-backed one is where repetition changes the
                  answer.
                </p>
              </div>

              <div className="mt-8">
                <ExportBundle evidence={evidence} />
              </div>
            </>
          ) : (
            <EmptyState
              {...emptyStates.notRun}
              ctaLabel="Pick a scenario"
              onCta={() => go("scenario")}
            />
          ))}

        {step === "repeat" &&
          (scenario && selected && evidence ? (
            <TwelveRuns scenario={scenario} subject={evidence.subject} label={selected.label} />
          ) : (
            <EmptyState
              {...(scenario ? emptyStates.noSubject : emptyStates.noScenario)}
              ctaLabel={scenario ? "Pick an agent" : "Pick a scenario"}
              onCta={() => go(scenario ? "subject" : "scenario")}
            />
          ))}
      </div>

      {bar && <ActionBar status={bar.status}>{bar.action}</ActionBar>}
    </div>
  );
}

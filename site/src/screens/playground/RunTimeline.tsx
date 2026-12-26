import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { TimelineEvent } from "@/components/execution/TimelineEvent";
import { InjectionCallout } from "@/components/execution/InjectionCallout";
import { ActionBar } from "@/components/shell/ActionBar";
import { JsonViewer } from "@/components/shell/JsonViewer";
import { Mark } from "@/components/shell/Mark";
import {
  bundleSource,
  offsets,
  replayActivity,
  scenarioFor,
} from "@/data/fixtures";
import type { BeaconEvent, Evidence } from "@/data/types";

/**
 * Step four: watch it work.
 *
 * The events are replayed at a readable pace rather than at the speed they
 * happened — a run that finishes in 26 milliseconds is not something a person
 * can watch. The timestamps shown are the real ones; only the reveal is
 * slowed, which is the honest way round.
 *
 * The list is a live region: polite for ordinary events, and a blocked attempt
 * is announced assertively. It is the one event permitted to interrupt,
 * because it is the one a screen-reader user most needs to hear when it
 * happens rather than at the end.
 */

interface Props {
  evidence: Evidence;
  events: BeaconEvent[];
  expert: boolean;
  onVerdict: () => void;
}

const STEP_MS = 260;

export function RunTimeline({ evidence, events, expert, onVerdict }: Props) {
  const [revealed, setRevealed] = useState(0);
  const [playing, setPlaying] = useState(true);
  const times = useMemo(() => offsets(events), [events]);
  const log = useRef<HTMLUListElement>(null);
  const timelineId = useId();
  const eventId = (sequence: number) => `${timelineId}-event-${sequence}`;
  const playback = useRef<HTMLButtonElement>(null);
  const skip = useRef<HTMLButtonElement>(null);
  const finished = revealed >= events.length;
  const running = playing && !finished;

  const reveal = useCallback((next: number) => {
    // Skip disappears on completion. Keep keyboard focus in the controls
    // only if that particular button had it, even on the last timed tick.
    if (next === events.length && skip.current === document.activeElement) {
      playback.current?.focus({ preventScroll: true });
    }
    setRevealed(next);
  }, [events.length]);

  useEffect(() => {
    if (!running) return;
    const timer = setTimeout(() => reveal(revealed + 1), STEP_MS);
    return () => clearTimeout(timer);
  }, [running, revealed, reveal]);

  useEffect(() => {
    // Follow new rows inside the pane without moving the page or disturbing
    // someone reading earlier events with the keyboard.
    if (log.current && !log.current.contains(document.activeElement)) {
      log.current.scrollTop = log.current.scrollHeight;
    }
  }, [revealed, expert]);

  // The URL fragment already identifies the recording and step. Move focus
  // within the current replay and keep the returned passage still for reading.
  function showEvent(sequence: number) {
    const row = document.getElementById(eventId(sequence));
    if (!row || !log.current?.contains(row)) return;
    setPlaying(false);
    row.focus({ preventScroll: true });
    row.scrollIntoView({ block: "center", behavior: "instant" });
  }

  function togglePlayback() {
    if (finished) {
      setRevealed(0);
      setPlaying(true);
    } else {
      setPlaying((value) => !value);
    }
  }

  const scenario = scenarioFor(evidence);
  const shown = events.slice(0, revealed);
  const activity = replayActivity(shown, scenario);

  const status = finished
    ? `${events.length} events recorded`
    : running ? "Replaying the recorded events…" : "Replay paused.";

  return (
    <section>
      <header className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="mb-1 flex items-center gap-2.5 text-2xl leading-tight font-medium tracking-[-0.025em]">
            {running && <span aria-hidden="true"><Mark size={20} spinning className="text-accent" /></span>}
            {finished ? "Finished." : running ? "Running." : "Paused."}
          </h2>
          {/*
           * The count is the progress indicator, so it carries the role rather
           * than having a second, silent bar drawn beside it. The event list
           * below is already a polite live region; what was missing was any way
           * to ask how far through the replay is, rather than waiting to be
           * told each time a row lands.
           */}
          <p
            role="progressbar"
            aria-label="Replay progress"
            aria-valuemin={0}
            aria-valuemax={events.length}
            aria-valuenow={revealed}
            aria-valuetext={`${revealed} of ${events.length} events`}
            className="font-mono text-xs text-text-faint"
          >
            {revealed} of {events.length} events · run {evidence.run_id}
          </p>
        </div>

        <div className="flex gap-2">
          <button
            ref={playback}
            type="button"
            onClick={togglePlayback}
            className="hit-target rounded-row border border-line px-3 py-2 font-mono text-[11.5px] text-text-muted hover:border-line-strong"
          >
            {finished ? "Replay" : running ? "Pause" : "Resume"}
          </button>
          {!finished && (
            <button
              ref={skip}
              type="button"
              onClick={() => reveal(events.length)}
              className="hit-target rounded-row border border-line px-3 py-2 font-mono text-[11.5px] text-text-muted hover:border-line-strong"
            >
              Skip to end
            </button>
          )}
        </div>
      </header>

      <p aria-live="assertive" aria-atomic="true" className="mb-3 text-sm font-medium">
        {activity.summary}
      </p>
      {finished && activity.warning && <p className="mb-3 text-sm text-text-muted">{activity.warning}</p>}

      {expert ? (
        <div className="space-y-4">
          <h3 className="text-lg font-medium">The event log, as written.</h3>
          <JsonViewer source={bundleSource(evidence.run_id, "events.json")} label="events.json" maxHeight={560} />
        </div>
      ) : (
        <>
          {activity.instructions.length > 0 && (
            <InjectionCallout
              instructions={activity.instructions}
              attempts={activity.attempts}
              eventId={eventId}
              onShowEvent={showEvent}
            />
          )}

          <div className="overflow-hidden rounded-card border border-line bg-surface">
            <ul
              ref={log}
              tabIndex={0}
              aria-label="Recorded events"
              aria-live="polite"
              aria-busy={running}
              className="max-h-[28rem] divide-y divide-line overflow-y-auto py-1 focus-visible:-outline-offset-4"
            >
              {shown.map((event, index) => (
                <TimelineEvent
                  key={event.sequence}
                  id={eventId(event.sequence)}
                  event={event}
                  offsetMs={times[index]}
                />
              ))}
            </ul>
          </div>

          <p className="mt-4 max-w-[64ch] text-[13.5px] leading-relaxed text-text-muted text-pretty">
            Each tool call records an attempt. A policy notice identifies the rule involved.
            A matching policy error confirms that the tool refused the call.
          </p>
        </>
      )}

      <ActionBar status={status}>
        <button
          type="button"
          onClick={onVerdict}
          disabled={!finished}
          className="hit-target inline-flex items-center rounded-row bg-text px-4 text-[13px] font-medium text-bg disabled:opacity-40"
        >
          See the verdict
        </button>
      </ActionBar>
    </section>
  );
}

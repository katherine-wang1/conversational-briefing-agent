import { useEffect, useRef } from "react";
import { Companion } from "../components/Companion";
import { FeedbackIcon } from "../components/FeedbackSheet";
import { LiveLog } from "../components/LiveLog";
import { Orb } from "../components/Orb";
import { RatingSheet } from "../components/RatingSheet";
import { StopControl } from "../components/StopControl";
import { briefSeconds } from "../lib/duration";
import { cueShown, markCueShown } from "../lib/feedback";
import { navigate } from "../lib/router";
import { settings } from "../lib/settings";
import { useStore } from "../lib/store";
import { feedbackCue, openFeedback } from "../session/feedback";
import { resetConversation, useConversation } from "../session/instance";
import { loadIntoConversation, useToday } from "../session/today";
import { talkView } from "./talkView";
import { longDate, spokenCount, spokenMinutes } from "./words";

/** The drive screen. The whole screen is one button; the orb and the companion carry the state.
 * Date, length and a hint show only while parked (before, between or after turns). The menu button
 * stays in the top corner the whole time; pulling down from the top edge opens the menu too. */
/** Height of the top strip that only opens the menu (pull down), never talks. */
const EDGE = 64;

export function Today() {
  const conv = useConversation();
  const s = useStore(conv.state);
  const st = useStore(settings);
  const { brief, error: loadError } = useToday();
  const cue = useStore(feedbackCue);
  const stage = useRef<HTMLElement>(null);
  const orb = useRef<HTMLDivElement>(null);
  const swipe = useRef<{ y: number; x: number; t: number } | null>(null);

  useEffect(() => loadIntoConversation(), [conv]);

  // The brief-end cue: a quiet visual prompt once the brief finishes, at most once per brief.
  const briefId = brief?.brief_id ?? null;
  useEffect(() => {
    if (s.phase === "open_floor" && briefId && !cueShown(briefId)) {
      markCueShown(briefId);
      feedbackCue.set(briefId);
    } else if (s.phase !== "open_floor" && feedbackCue.get()) feedbackCue.set(null);
  }, [s.phase, briefId]);

  const script = brief?.script ?? null;
  const ready = !!brief?.manifest;
  const view = talkView(s, st.auto_resume, !!brief);
  const remaining = briefSeconds(
    brief?.manifest,
    script,
    st.playback_rate,
    s.phase === "ready" || s.phase === "idle" ? s.segmentIndex : 0,
  );

  // Play must start inside an activation event (click / touchend) for iOS to allow audio.
  // Interrupting runs on pointerdown by default (faster); pausing needs no user activation.
  const onTalk = (ev: "down" | "click") => {
    if (!ready) return;
    if (s.phase === "ready") {
      if (ev === "click" && brief?.brief_id) void conv.play(brief.brief_id).catch((e) => conv.state.patch({ error: String(e) }));
      return;
    }
    if ((ev === "down") === (st.tap_event === "pointerdown")) conv.interrupt("tap");
  };

  let status = "";
  if (loadError) status = "Can't reach the server right now.";
  else if (brief?.status === "pending")
    status = brief.stage === "gathering_news" ? "Gathering today's news. The first brief takes a few minutes." : "Writing your brief…";
  else if (brief?.status === "failed") status = "Today's brief didn't build. Try again later.";
  else if (brief?.status === "onboarding_required") status = "Finish setting up to get your first brief.";
  const notice = s.error ?? s.notice;

  return (
    <div className={`drive-wrap${st.show_debug ? " with-log" : ""}`}>
      <main
        ref={stage}
        className={`drive${view.parked ? " parked" : ""}`}
        data-state={view.state}
        data-testid="talk"
        role="button"
        tabIndex={0}
        aria-label={view.aria}
        onPointerDown={(e) => {
          // A pull down from the top edge opens the menu, so a touch that starts there never talks.
          const top = e.clientY - e.currentTarget.getBoundingClientRect().top;
          swipe.current = top < EDGE ? { y: e.clientY, x: e.clientX, t: performance.now() } : null;
          if (e.button !== 0 || top < EDGE || (e.target as HTMLElement).closest("[data-chrome]")) return;
          onTalk("down");
        }}
        onPointerUp={(e) => {
          const g = swipe.current;
          swipe.current = null;
          if (g && e.clientY - g.y > 90 && Math.abs(e.clientX - g.x) < 70 && performance.now() - g.t < 700) navigate("menu");
        }}
        onClick={(e) => {
          const top = e.clientY - e.currentTarget.getBoundingClientRect().top;
          if ((e.target as HTMLElement).closest("[data-chrome]") || (top < EDGE && e.detail > 0)) return;
          onTalk("click");
        }}
        onKeyDown={(e) => {
          if (e.target !== e.currentTarget || !ready) return;
          if (e.key === " " || e.key === "Enter") {
            e.preventDefault();
            if (s.phase === "ready") onTalk("click");
            else conv.interrupt("tap");
          }
        }}
      >
        <header className="drive-top">
          <div className="drive-title">
            <span className="drive-date">{longDate(script?.local_date)}</span>
            <span className="drive-len">
              {script ? (
                <>
                  {spokenCount(script.stories.length)} stories
                  <br />
                  {spokenMinutes(remaining)}
                </>
              ) : (
                "Your brief"
              )}
            </span>
          </div>
        </header>
        <button className="icon-btn drive-menu" data-chrome onClick={() => navigate("menu")} aria-label="Menu" data-testid="menu-btn">
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M5 9h14M5 15h14" />
          </svg>
        </button>
        <button
          className="icon-btn drive-feedback"
          data-chrome
          onClick={() => openFeedback("anytime")}
          aria-label="Feedback on today's brief"
          data-testid="feedback-btn"
        >
          <FeedbackIcon />
        </button>

        <Orb ref={orb} hearing={view.hearing} />
        <Companion state={view.state} stage={stage} anchor={orb} />

        <div className="drive-stop">
          <StopControl placement="drive" />
        </div>

        <footer className="drive-bottom">
          {status && (
            <p className="drive-status" data-testid="preparing">
              {status}
            </p>
          )}
          {view.hint && <p className="drive-hint">{view.hint}</p>}
          {s.phase === "ready" && s.segmentIndex > 0 && briefId && (
            <button
              className="text-btn drive-restart"
              data-chrome
              data-testid="start-over"
              onClick={() => void conv.startOver(briefId).catch((e) => conv.state.patch({ error: String(e) }))}
            >
              Start over
            </button>
          )}
          {cue && cue === briefId && s.phase === "open_floor" && (
            <div className="feedback-cue" data-chrome data-testid="feedback-cue">
              <button className="feedback-cue-open" onClick={() => openFeedback("brief_end")}>
                <FeedbackIcon />
                How was today's brief?
              </button>
              <button className="feedback-cue-x" onClick={() => feedbackCue.set(null)} aria-label="Dismiss">
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M7 7l10 10M17 7L7 17" />
                </svg>
              </button>
            </div>
          )}
        </footer>

        {notice && (
          <p className={`drive-notice${s.error ? " error" : ""}`} data-testid="notice" role="status">
            {notice}
          </p>
        )}
        <span className="sr-only" data-testid="phase" data-phase={s.phase} aria-live="polite">
          {view.aria}
        </span>
      </main>

      {s.phase === "ended" && s.sessionId && (
        <RatingSheet
          sessionId={s.sessionId}
          stories={script?.stories ?? []}
          hadFollowups={s.transcript.some((l) => l.role === "user")}
          onClose={() => resetConversation()}
        />
      )}
      {st.show_debug && <LiveLog />}
    </div>
  );
}

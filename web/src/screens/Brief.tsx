import { useEffect, useRef, useState } from "react";
import { PLAYBACK_RATES } from "../audio/output";
import { ErrorLine, Page } from "../components/Page";
import { Sources } from "../components/Sources";
import { navigate } from "../lib/router";
import { settings } from "../lib/settings";
import { useStore } from "../lib/store";
import { updateSetting } from "../lib/updateSetting";
import { useConversation } from "../session/instance";
import { useToday } from "../session/today";

/** Today's brief when you can look: where you are, what was said (with sources), and the controls
 * that don't belong on the drive screen (skip, next, speed, typing a question, ending). */
export function Brief() {
  const conv = useConversation();
  const s = useStore(conv.state);
  const st = useStore(settings);
  const { brief } = useToday();
  const [typed, setTyped] = useState("");
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [s.transcript.length, s.interim]);

  const script = brief?.script ?? null;
  const live = !["idle", "ready", "ended"].includes(s.phase);
  const canSkip = ["playing", "paused", "answering"].includes(s.phase);
  const nextRate =
    PLAYBACK_RATES[
      (PLAYBACK_RATES.indexOf(st.playback_rate as (typeof PLAYBACK_RATES)[number]) + 1) % PLAYBACK_RATES.length
    ];
  const sentence = script?.sentences.find((x) => x.sid === brief?.manifest?.segments[s.segmentIndex]?.sid);

  return (
    <Page title={live ? "This conversation" : "Today's brief"} className="brief-page">
      {script && (
        <ol className="stories" data-testid="story-card">
          {script.stories.map((story, i) => {
            const now = story.story_ref === s.storyRef && live;
            return (
              <li key={story.story_ref} className={now ? "now" : ""}>
                <span className="num">{String(i + 1).padStart(2, "0")}</span>
                <span>
                  {story.headline}
                  <em>{story.why_tag}</em>
                  {now && sentence && s.phase === "playing" && <span className="now-line">{sentence.text}</span>}
                </span>
              </li>
            );
          })}
        </ol>
      )}

      <div className="controls">
        <button className="text-btn" onClick={() => conv.skip()} disabled={!canSkip} data-testid="skip">
          Skip story
        </button>
        <button className="text-btn" onClick={() => conv.next()} disabled={!canSkip} data-testid="next">
          Next sentence
        </button>
        <button
          className="text-btn"
          onClick={() => updateSetting("playback_rate", nextRate)}
          aria-label={`Voice speed ${st.playback_rate}×. Change to ${nextRate}×`}
          data-testid="speed"
        >
          {st.playback_rate.toFixed(1)}× speed
        </button>
        {s.phase === "paused" && (s.pendingResume !== null || s.interruptedAt) && (
          <button
            className="text-btn strong"
            onClick={() => {
              const seg = s.pendingResume ?? s.interruptedAt?.segment_id;
              if (seg) conv.resumeBrief(seg, true);
            }}
          >
            Resume the brief
          </button>
        )}
        {live && (
          <button
            className="text-btn danger"
            onClick={() => {
              conv.end();
              navigate("today");
            }}
            data-testid="end"
          >
            End session
          </button>
        )}
      </div>

      <section className="transcript" data-testid="transcript">
        {s.transcript.length === 0 && !s.interim && (
          <p className="soft">
            {live ? "Tap the screen while driving to ask a question. What you ask and what I say shows up here." : "Nothing said yet."}
          </p>
        )}
        {s.transcript.map((l) => (
          <div key={l.id} className={`line ${l.role}${l.pending ? " pending" : ""}`}>
            <span className="who">{l.role === "user" ? "You" : "The Daily"}</span>
            <p>{l.text}</p>
            {l.role === "agent" && <Sources sources={l.sources} citations={l.citations} />}
          </div>
        ))}
        {s.phase === "listening" && s.interim && (
          <div className="line user interim">
            <span className="who">You</span>
            <p>{s.interim}</p>
          </div>
        )}
        <div ref={endRef} />
      </section>

      {s.error && <ErrorLine>{s.error}</ErrorLine>}

      <form
        className="ask"
        onSubmit={(e) => {
          e.preventDefault();
          if (!typed.trim()) return;
          conv.sendText(typed);
          setTyped("");
        }}
      >
        <input
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          placeholder={s.sessionId ? "Type a question" : "Start the brief to ask questions"}
          disabled={!s.sessionId}
          aria-label="Type a question"
          id="ask-input"
        />
        <button type="submit" className="text-btn strong" disabled={!s.sessionId || !typed.trim()}>
          Ask
        </button>
      </form>
    </Page>
  );
}

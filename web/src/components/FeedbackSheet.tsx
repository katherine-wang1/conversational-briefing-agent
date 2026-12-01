import { useEffect, useRef, useState } from "react";
import { browserSttSupported, BrowserStt } from "../audio/browserStt";
import { FEEDBACK_MAX_CHARS } from "../contracts/api";
import { api } from "../lib/api";
import { FeedbackDraft, type FeedbackContext } from "../lib/feedback";
import { useStore } from "../lib/store";
import { ErrorLine } from "./Page";

/** "How was today's brief?": talk (browser speech-to-text, shown live and editable) or type, then
 * send. Opened from the menu, the drive screen, the brief-end cue or the rating sheet. Talking here
 * goes to POST /api/feedback, never to the voice session. */
export function FeedbackSheet({ ctx, onClose }: { ctx: FeedbackContext; onClose: () => void }) {
  const [draft] = useState(
    () =>
      new FeedbackDraft(ctx, {
        post: (body) => api.postFeedback(body),
        makeStt: browserSttSupported() ? (onText) => new BrowserStt(onText) : null,
        onClose,
      }),
  );
  const d = useStore(draft.state);
  const text = useRef<HTMLTextAreaElement>(null);

  useEffect(() => () => draft.dispose(), [draft]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") draft.cancel();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [draft]);
  // Typing is the fallback; focus it only where there is no mic to tap.
  useEffect(() => {
    if (!draft.canSpeak) text.current?.focus();
  }, [draft]);

  const busy = d.status === "sending";

  return (
    <div className="sheet-backdrop feedback-backdrop">
      <div
        className="sheet feedback-sheet"
        role="dialog"
        aria-modal="true"
        aria-label="Feedback"
        data-testid="feedback-sheet"
        data-moment={ctx.moment}
      >
        {d.status === "sent" ? (
          <p className="feedback-done" role="status" data-testid="feedback-sent">
            Got it, thanks.
          </p>
        ) : (
          <>
            <h2>How was today's brief?</h2>
            <p className="small soft">
              {draft.canSpeak ? "Say it or type it." : "Type it here."} Anything about the stories, the answers or the
              app.
            </p>
            <div className={`feedback-input${d.listening ? " listening" : ""}`}>
              <textarea
                ref={text}
                rows={4}
                value={d.text}
                maxLength={FEEDBACK_MAX_CHARS}
                placeholder={draft.canSpeak ? "Tap the mic and talk, or type" : "What worked, what didn't"}
                aria-label="Your feedback"
                data-testid="feedback-text"
                disabled={busy}
                onChange={(e) => draft.setText(e.target.value)}
              />
              {draft.canSpeak && (
                <button
                  type="button"
                  className={`mic-btn${d.listening ? " on" : ""}`}
                  aria-pressed={d.listening}
                  aria-label={d.listening ? "Stop listening" : "Talk"}
                  data-testid="feedback-mic"
                  disabled={busy}
                  onClick={() => draft.toggleMic()}
                >
                  <svg viewBox="0 0 24 24" aria-hidden="true">
                    <rect x="9" y="3" width="6" height="11" rx="3" />
                    <path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21" />
                  </svg>
                </button>
              )}
            </div>
            {d.listening && <p className="small soft feedback-note">Listening. Tap the mic when you're done.</p>}
            {d.micError && <p className="small soft feedback-note">{d.micError}</p>}
            {d.error && <ErrorLine>{d.error}</ErrorLine>}
            <div className="row">
              <button className="secondary grow" onClick={() => draft.cancel()} data-testid="feedback-cancel">
                Cancel
              </button>
              <button
                className="primary grow"
                disabled={!d.text.trim() || busy}
                onClick={() => void draft.send()}
                data-testid="feedback-send"
              >
                {busy ? "Sending…" : "Send"}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

/** Small speech-bubble glyph for feedback entry points. */
export function FeedbackIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="M5 5.5h14a1.5 1.5 0 0 1 1.5 1.5v8.5A1.5 1.5 0 0 1 19 17H11l-4.5 3.5V17H5a1.5 1.5 0 0 1-1.5-1.5V7A1.5 1.5 0 0 1 5 5.5z" />
      <path d="M8 10h8M8 13h5" />
    </svg>
  );
}

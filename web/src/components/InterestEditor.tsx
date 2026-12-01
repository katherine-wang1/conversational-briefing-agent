import { useEffect, useState } from "react";
import { browserSttSupported, BrowserStt } from "../audio/browserStt";
import type { Interest } from "../contracts/brief";
import { api } from "../lib/api";
import { describeChange, InterestEditDraft } from "../lib/interestEdit";
import { useStore } from "../lib/store";
import { ErrorLine } from "./Page";

/** "Tell me what to change": talk (browser speech-to-text, live and editable) or type, Send →
 * proposed before/after changes, each removable → Apply (or Cancel). */
export function InterestEditor({ onApplied }: { onApplied: (interests: Interest[]) => void }) {
  const [draft] = useState(
    () =>
      new InterestEditDraft({
        propose: (text) => api.proposeInterestChanges(text),
        apply: (changes) => api.applyInterestChanges(changes),
        makeStt: browserSttSupported() ? (onText) => new BrowserStt(onText) : null,
        onApplied: (xs) => onApplied(xs),
      }),
  );
  const d = useStore(draft.state);
  useEffect(() => () => draft.dispose(), [draft]);

  const editing = d.status === "editing" || d.status === "proposing";
  const busy = d.status === "proposing" || d.status === "applying";

  return (
    <section className="interest-edit" data-testid="interest-edit" data-status={d.status}>
      <h2 className="group">Tell me what to change</h2>
      {editing ? (
        <>
          <div className={`feedback-input interest-edit-input${d.listening ? " listening" : ""}`}>
            <textarea
              rows={3}
              value={d.text}
              maxLength={2000}
              placeholder={draft.canSpeak ? "Tap the mic: “drop robotics, more on enterprise AI”" : "e.g. drop robotics, more on enterprise AI"}
              aria-label="What to change"
              data-testid="interest-edit-text"
              disabled={busy}
              onChange={(e) => draft.setText(e.target.value)}
            />
            {draft.canSpeak && (
              <button
                type="button"
                className={`mic-btn${d.listening ? " on" : ""}`}
                aria-pressed={d.listening}
                aria-label={d.listening ? "Stop listening" : "Talk"}
                data-testid="interest-edit-mic"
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
          {d.listening && <p className="small soft interest-edit-note">Listening. Tap the mic when you're done.</p>}
          {d.micError && <p className="small soft interest-edit-note">{d.micError}</p>}
          {d.summary && (
            <p className="interest-edit-summary" data-testid="interest-edit-summary">
              {d.summary}
            </p>
          )}
          {d.error && <ErrorLine>{d.error}</ErrorLine>}
          {d.done && (
            <p className="small soft interest-edit-note" role="status" data-testid="interest-edit-done">
              {d.done}
            </p>
          )}
          <div className="row">
            {(d.text || d.summary) && (
              <button className="secondary grow" onClick={() => draft.cancel()} disabled={busy} data-testid="interest-edit-cancel">
                Cancel
              </button>
            )}
            <button
              className="primary grow"
              disabled={!d.text.trim() || busy}
              onClick={() => void draft.send()}
              data-testid="interest-edit-send"
            >
              {d.status === "proposing" ? "Thinking…" : "Send"}
            </button>
          </div>
        </>
      ) : (
        <>
          <p className="interest-edit-summary" data-testid="interest-edit-summary">
            {d.summary}
          </p>
          <ul className="changes" data-testid="interest-changes">
            {d.changes.map((c, i) => {
              const v = describeChange(c);
              return (
                <li key={`${i}-${c.op}-${c.label}`} className={`change op-${c.op}`} data-testid="interest-change" data-op={c.op}>
                  <div className="grow">
                    <div className="change-head">
                      <span className="change-op">{v.verb}</span>
                      <span className="change-label">{v.label}</span>
                    </div>
                    <div className="small soft change-weights">
                      {v.before && <span>{v.before}</span>}
                      {v.before && v.after && <span aria-hidden="true"> → </span>}
                      {v.before && v.after && <span className="sr-only"> to </span>}
                      {v.after && <span className="change-after">{v.after}</span>}
                    </div>
                  </div>
                  <button
                    className="icon-btn change-x"
                    aria-label={`Don't ${v.verb.toLowerCase()} ${v.label}`}
                    data-testid="interest-change-remove"
                    disabled={busy}
                    onClick={() => draft.removeChange(i)}
                  >
                    <svg viewBox="0 0 24 24" aria-hidden="true">
                      <path d="M7 7l10 10M17 7L7 17" />
                    </svg>
                  </button>
                </li>
              );
            })}
          </ul>
          {d.changes.length === 0 && <p className="small soft">No changes left. Cancel, or start again.</p>}
          {d.error && <ErrorLine>{d.error}</ErrorLine>}
          <div className="row">
            <button className="secondary grow" onClick={() => draft.cancel()} disabled={busy} data-testid="interest-edit-cancel">
              Cancel
            </button>
            <button
              className="primary grow"
              disabled={d.changes.length === 0 || busy}
              onClick={() => void draft.apply()}
              data-testid="interest-edit-apply"
            >
              {d.status === "applying" ? "Applying…" : "Apply"}
            </button>
          </div>
        </>
      )}
    </section>
  );
}

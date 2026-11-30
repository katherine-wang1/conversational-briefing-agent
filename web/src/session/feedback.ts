import type { FeedbackMoment } from "../contracts/api";
import type { FeedbackContext } from "../lib/feedback";
import { Store } from "../lib/store";
import { getConversation } from "./instance";
import { today } from "./today";

/** The open feedback sheet (null when closed). One sheet for the whole app, rendered by App. */
export const feedbackSheet = new Store<FeedbackContext | null>(null);

/** The brief the "How was today's brief?" cue is showing for on the drive screen, if any. */
export const feedbackCue = new Store<string | null>(null);

/** Open the sheet. Holds the conversation locally (brief or answer audio stops, nothing is sent to
 * the voice session); the listener resumes when they want. */
export function openFeedback(moment: FeedbackMoment): void {
  const conv = getConversation();
  const s = conv.state.get();
  const midBrief = ["playing", "paused", "listening", "thinking", "answering"].includes(s.phase);
  conv.hold();
  feedbackCue.set(null);
  feedbackSheet.set({
    moment,
    brief_id: today.get().brief?.brief_id ?? null,
    session_id: s.sessionId,
    story_ref: moment === "anytime" && midBrief ? s.storyRef : null,
  });
}

export function closeFeedback(): void {
  feedbackSheet.set(null);
}

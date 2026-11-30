import type { ConvState } from "../session/conversation";

/** The drive screen's look for each conversation phase. The screen is one tap target; state is
 * carried by the orb's colour and motion, so there is no visible label while driving. */
export type DriveState = "ready" | "playing" | "listening" | "thinking" | "speaking";

export interface TalkView {
  /** Palette and motion of the orb, the room and the companion. */
  state: DriveState;
  /** Parked: not in a live turn, so the date, length, menu and a short hint may show. */
  parked: boolean;
  /** One quiet line under the orb while parked ("" when nothing to say). */
  hint: string;
  /** Accessible name of the whole screen (it is one big button). */
  aria: string;
  /** The user's voice has been detected while listening (the orb swells). */
  hearing: boolean;
  /** Offer "Resume the brief" while parked (paused without auto-resume). */
  canResume: boolean;
}

export function talkView(
  s: Pick<ConvState, "phase" | "speechDetected" | "pendingResume" | "interruptedAt" | "segmentIndex"> & { held?: boolean },
  autoResume: boolean,
  loaded: boolean,
): TalkView {
  const v = (state: DriveState, parked: boolean, hint: string, aria: string, canResume = false): TalkView => ({
    state,
    parked,
    hint,
    aria,
    hearing: s.phase === "listening" && s.speechDetected,
    canResume,
  });
  switch (s.phase) {
    case "idle":
      return v("ready", true, loaded ? "" : "Getting your brief…", loaded ? "Talk" : "Loading");
    case "ready":
      return s.segmentIndex > 0
        ? v("ready", true, "Tap anywhere to resume", "Resume today's brief")
        : v("ready", true, "Tap anywhere to start", "Play today's brief");
    case "playing":
      return v("playing", false, "", "Tap to ask a question");
    case "listening":
      return v("listening", false, "", "Listening. Tap when you're done.");
    case "thinking":
      return v("thinking", false, "", "Thinking. Tap to ask something else.");
    case "answering":
      return v("speaking", false, "", "Answering. Tap to cut in.");
    case "paused":
      if (autoResume && !s.held && (s.pendingResume !== null || s.interruptedAt))
        return v("playing", false, "", "Going back to the brief. Tap to ask something else.");
      return v("ready", true, "Paused. Tap to ask a question.", "Tap to ask a question", true);
    case "open_floor":
      return v("ready", true, "That's the brief. Tap to ask about anything.", "Tap to ask a question");
    case "ended":
      return v("ready", true, "", "Session ended");
  }
}

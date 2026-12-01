// The stop control (Kate, 2026-12-01: "there's no way to stop the briefing / talking even when I
// leave to go to the menu"). Pure helpers, so the rules are testable without audio.

import type { Route } from "../lib/router";
import type { ConvState } from "./conversation";

export type StopAction = "pause" | "stop" | "resume";

export interface StopControl {
  action: StopAction;
  /** Visible label. */
  label: string;
  /** Accessible name. */
  aria: string;
}

/** What the stop control offers in this state, or null when there is nothing to stop or resume.
 *  - brief playing (or about to auto-resume): pause it at its position
 *  - an answer being prepared, spoken, or the mic open: stop it
 *  - paused with somewhere to go back to: resume */
export function stopControl(
  s: Pick<ConvState, "phase" | "pendingResume" | "interruptedAt"> & { held?: boolean; awaitingReply?: boolean },
  autoResume: boolean,
): StopControl | null {
  const resumable = s.pendingResume !== null || !!s.interruptedAt;
  switch (s.phase) {
    case "playing":
      return { action: "pause", label: "Pause", aria: "Pause the brief" };
    case "answering":
    case "thinking":
      return { action: "stop", label: "Stop", aria: "Stop talking" };
    case "listening":
      return { action: "stop", label: "Stop", aria: "Stop listening" };
    case "paused":
      // About to resume by itself: offer to pause. Not while the agent waits for a reply (VO-11).
      if (autoResume && !s.held && !s.awaitingReply && resumable) {
        return { action: "pause", label: "Pause", aria: "Pause the brief" };
      }
      return resumable ? { action: "resume", label: "Resume", aria: "Resume the brief" } : null;
    default:
      return null;
  }
}

/** Pages that pause playback and stop answer audio when opened. The drive screen plays; the brief
 * page ("This conversation") is read alongside the audio and has its own controls. */
const PAUSING_ROUTES: Route[] = ["menu", "history", "memory", "questions", "settings", "onboarding"];

export function routePausesPlayback(route: Route): boolean {
  return PAUSING_ROUTES.includes(route);
}

// Words that may surround "stop"/"pause" in a bare command ("okay stop", "pause it please").
const FILLER = new Set([
  "ok", "okay", "please", "just", "now", "the", "it", "that", "this", "talking", "playing", "there",
  "brief", "briefing", "hey", "um", "uh", "oh", "right", "can", "you", "could", "for", "a", "second",
  "moment", "minute", "wait", "go", "on", "and",
]);

/** True when a final transcript is only a stop/pause command ("stop", "Pause.", "okay, stop it
 * please"), not a question that happens to contain the word ("why did they stop the launch?"). */
export function isStopCommand(text: string): boolean {
  const words = text
    .toLowerCase()
    .replace(/[^a-z\s']/g, " ")
    .split(/\s+/)
    .filter(Boolean);
  if (words.length === 0 || words.length > 6) return false;
  let command = false;
  for (const w of words) {
    if (w === "stop" || w === "pause") command = true;
    else if (!FILLER.has(w)) return false;
  }
  return command;
}

// "Go on", "continue", "back to the brief": resume the paused brief now (VO-11). Mirrors
// `is_resume_command` in app/agents/voice/context.py.
const RESUME = [
  "go on", "continue", "keep going", "carry on", "resume", "back to the brief", "back to it",
  "go back to the brief", "continue the brief", "resume the brief", "play the brief",
];
const RESUME_FILLER = new Set(
  "ok okay so um uh please yeah yes now let's lets just then and well can you we the alright right".split(" "),
);

export function isResumeCommand(text: string): boolean {
  const t = text.toLowerCase().replace(/[’]/g, "'").replace(/[^a-z' ]+/g, " ").split(/\s+/).filter(Boolean);
  if (t.length === 0 || t.length > 7) return false;
  const joined = ` ${t.join(" ")} `;
  return RESUME.some((p) => joined.includes(` ${p} `) && t.every((w) => RESUME_FILLER.has(w) || p.split(" ").includes(w)));
}

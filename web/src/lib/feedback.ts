// Session feedback (docs/feedback/CONTRACT.md): the sheet's draft (speech or typing, send, cancel)
// and the per-brief memory of the "How was today's brief?" cue. No React here, so it is testable.

import {
  FEEDBACK_MAX_CHARS,
  type FeedbackCreated,
  type FeedbackMoment,
  type FeedbackRequest,
} from "../contracts/api";
import { ApiError } from "./api";
import { Store } from "./store";

/** Where the sheet was opened from, captured when it opens. */
export interface FeedbackContext {
  moment: FeedbackMoment;
  brief_id: string | null;
  session_id: string | null;
  story_ref: string | null;
}

/** The part of BrowserStt the sheet uses. */
export interface SttLike {
  start(): void;
  finish(timeoutMs?: number): Promise<string>;
  abort(): void;
  error: string | null;
}

export interface FeedbackDraftDeps {
  post(body: FeedbackRequest): Promise<FeedbackCreated>;
  /** Speech-to-text factory; null when the browser has none (the sheet is then text only). */
  makeStt: ((onText: (text: string) => void) => SttLike) | null;
  /** Called once, after Cancel or after the confirmation has shown. */
  onClose(): void;
  /** How long "Got it, thanks" shows before the sheet closes. */
  confirmMs?: number;
}

export interface FeedbackDraftState {
  text: string;
  listening: boolean;
  /** Speech produced some of the text (source "button"; otherwise "typed"). */
  usedSpeech: boolean;
  status: "editing" | "sending" | "sent" | "error";
  error: string | null;
  /** Speech recognition trouble; typing still works. */
  micError: string | null;
}

const join = (a: string, b: string) => [a.trim(), b.trim()].filter(Boolean).join(" ");

export class FeedbackDraft {
  readonly state = new Store<FeedbackDraftState>({
    text: "",
    listening: false,
    usedSpeech: false,
    status: "editing",
    error: null,
    micError: null,
  });
  private stt: SttLike | null = null;
  /** Text before the mic started; speech is appended to it. */
  private base = "";
  private timer: ReturnType<typeof setTimeout> | null = null;
  private closed = false;

  constructor(
    readonly ctx: FeedbackContext,
    private deps: FeedbackDraftDeps,
  ) {}

  get canSpeak(): boolean {
    return this.deps.makeStt !== null;
  }

  private get s() {
    return this.state.get();
  }

  /** Typing. While the mic is on, typing takes over: the mic stops and keeps nothing more. */
  setText(text: string): void {
    if (this.stt) {
      this.stt.abort();
      this.stt = null;
    }
    this.state.patch({
      text,
      listening: false,
      ...(this.s.status === "error" ? { status: "editing" as const, error: null } : {}),
    });
  }

  startMic(): void {
    const make = this.deps.makeStt;
    if (!make || this.stt || this.s.status === "sending" || this.s.status === "sent") return;
    this.base = this.s.text;
    const stt = make((heard) => {
      if (this.stt !== stt) return;
      this.state.patch({ text: join(this.base, heard), usedSpeech: this.s.usedSpeech || !!heard.trim() });
    });
    try {
      stt.start();
    } catch {
      this.state.patch({ micError: "Speech recognition isn't available here. Type instead." });
      return;
    }
    this.stt = stt;
    this.state.patch({ listening: true, micError: null });
  }

  /** Stop listening and keep the final words. */
  async stopMic(): Promise<void> {
    const stt = this.stt;
    if (!stt) return;
    const heard = await stt.finish();
    if (this.stt !== stt) return;
    this.stt = null;
    this.state.patch({
      listening: false,
      text: join(this.base, heard),
      usedSpeech: this.s.usedSpeech || !!heard.trim(),
      micError: stt.error ? `Speech recognition stopped (${stt.error}). You can type instead.` : null,
    });
  }

  toggleMic(): void {
    if (this.stt) void this.stopMic();
    else this.startMic();
  }

  async send(): Promise<void> {
    if (this.closed || this.s.status === "sending" || this.s.status === "sent") return;
    if (this.stt) await this.stopMic();
    const text = this.s.text.trim();
    if (!text) return;
    if (text.length > FEEDBACK_MAX_CHARS) {
      this.state.patch({ status: "error", error: `That's over ${FEEDBACK_MAX_CHARS} characters. Trim it a little.` });
      return;
    }
    this.state.patch({ status: "sending", error: null });
    try {
      await this.deps.post({
        text,
        brief_id: this.ctx.brief_id,
        session_id: this.ctx.session_id,
        source: this.s.usedSpeech ? "button" : "typed",
        moment: this.ctx.moment,
        story_ref: this.ctx.story_ref,
      });
    } catch (err) {
      if (this.closed) return;
      const why =
        err instanceof ApiError ? `Couldn't send that (${err.status}).` : "Couldn't reach the server.";
      this.state.patch({ status: "error", error: `${why} Your words are still here; try again.` });
      return;
    }
    if (this.closed) return;
    this.state.patch({ status: "sent" });
    this.timer = setTimeout(() => this.close(), this.deps.confirmMs ?? 1400);
  }

  cancel(): void {
    this.close();
  }

  /** On unmount: stop the mic and the confirmation timer, without calling onClose. Not final
   * (React StrictMode unmounts and remounts once in development). */
  dispose(): void {
    this.stt?.abort();
    this.stt = null;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    if (this.s.listening) this.state.patch({ listening: false });
  }

  private close() {
    if (this.closed) return;
    this.closed = true;
    this.dispose();
    this.deps.onClose();
  }
}

// ---- the brief-end cue: shown at most once per brief, per device ---------------------------------

const CUE_KEY = "briefing.feedbackCue";

function shownIds(): string[] {
  try {
    const v = JSON.parse(localStorage.getItem(CUE_KEY) ?? "[]") as unknown;
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

export function cueShown(briefId: string): boolean {
  return shownIds().includes(briefId);
}

export function markCueShown(briefId: string): void {
  try {
    const ids = shownIds().filter((x) => x !== briefId);
    localStorage.setItem(CUE_KEY, JSON.stringify([...ids, briefId].slice(-30)));
  } catch {
    /* storage unavailable: the cue may show again, which is harmless */
  }
}

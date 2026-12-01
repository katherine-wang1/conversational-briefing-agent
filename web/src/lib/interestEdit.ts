// "Tell me what to change" on the Memory page (docs/feedback/INTERESTS_CONTRACT.md): say or type
// the change, review the proposed before/after list (each change removable), apply or cancel.
// No React here, so it is testable.

import type { InterestChange, InterestProposal } from "../contracts/api";
import type { Interest } from "../contracts/brief";
import { ApiError } from "./api";
import type { SttLike } from "./feedback";
import { Store } from "./store";

export type WeightLevel = "low" | "medium" | "high";

/** Weights shown as words: below 0.4 low, below 0.8 medium, else high (onboarding default 0.5 is
 * medium). */
export function weightLevel(w: number): WeightLevel {
  if (w < 0.4) return "low";
  if (w < 0.8) return "medium";
  return "high";
}

const VERB: Record<InterestChange["op"], string> = {
  add: "Add",
  remove: "Remove",
  more: "More",
  less: "Less",
  pin: "Pin",
  unpin: "Unpin",
};

/** One row of the review list: what changes and how it reads before and after. */
export function describeChange(c: InterestChange): { verb: string; label: string; before: string; after: string } {
  const lvl = (w: number | null) => (w === null || w === undefined ? null : weightLevel(w));
  let before = lvl(c.before) ?? "";
  let after = lvl(c.after) ?? "";
  switch (c.op) {
    case "add":
      before = "new";
      after = after || "medium";
      break;
    case "remove":
      after = "removed";
      break;
    case "more":
    case "less":
      // A step within one band would read "high → high".
      if (before && before === after) after = c.op === "more" ? `${after}, stronger` : `${after}, weaker`;
      break;
    case "pin":
      after = after ? `${after}, pinned` : "pinned";
      break;
    case "unpin":
      after = after ? `${after}, not pinned` : "not pinned";
      break;
  }
  return { verb: VERB[c.op], label: c.label, before, after };
}

export interface InterestEditDeps {
  propose(text: string): Promise<InterestProposal>;
  apply(changes: InterestChange[]): Promise<Interest[]>;
  /** Speech-to-text factory; null when the browser has none (the box is then text only). */
  makeStt: ((onText: (text: string) => void) => SttLike) | null;
  /** The interests after a successful apply. */
  onApplied(interests: Interest[]): void;
}

export interface InterestEditState {
  text: string;
  listening: boolean;
  /** editing: typing/talking; proposing/applying: waiting; review: showing proposed changes. */
  status: "editing" | "proposing" | "review" | "applying";
  summary: string | null;
  changes: InterestChange[];
  error: string | null;
  micError: string | null;
  /** One line after applying ("Done. Your interests are updated."). */
  done: string | null;
}

const EMPTY: InterestEditState = {
  text: "",
  listening: false,
  status: "editing",
  summary: null,
  changes: [],
  error: null,
  micError: null,
  done: null,
};

const join = (a: string, b: string) => [a.trim(), b.trim()].filter(Boolean).join(" ");

function why(err: unknown, what: string): string {
  return err instanceof ApiError ? `Couldn't ${what} (${err.status}).` : "Couldn't reach the server.";
}

export class InterestEditDraft {
  readonly state = new Store<InterestEditState>({ ...EMPTY });
  private stt: SttLike | null = null;
  private base = "";
  private gen = 0;

  constructor(private deps: InterestEditDeps) {}

  get canSpeak(): boolean {
    return this.deps.makeStt !== null;
  }

  private get s() {
    return this.state.get();
  }

  setText(text: string): void {
    if (this.stt) {
      this.stt.abort();
      this.stt = null;
    }
    this.state.patch({ text, listening: false, error: null, done: null });
  }

  startMic(): void {
    const make = this.deps.makeStt;
    if (!make || this.stt || this.s.status !== "editing") return;
    this.base = this.s.text;
    const stt = make((heard) => {
      if (this.stt !== stt) return;
      this.state.patch({ text: join(this.base, heard) });
    });
    try {
      stt.start();
    } catch {
      this.state.patch({ micError: "Speech recognition isn't available here. Type instead." });
      return;
    }
    this.stt = stt;
    this.state.patch({ listening: true, micError: null, error: null, done: null });
  }

  async stopMic(): Promise<void> {
    const stt = this.stt;
    if (!stt) return;
    const heard = await stt.finish();
    if (this.stt !== stt) return;
    this.stt = null;
    this.state.patch({
      listening: false,
      text: join(this.base, heard),
      micError: stt.error ? `Speech recognition stopped (${stt.error}). You can type instead.` : null,
    });
  }

  toggleMic(): void {
    if (this.stt) void this.stopMic();
    else this.startMic();
  }

  /** Send the words to `propose`. Errors keep the words; an unclear request (no changes) keeps
   * them too and shows the server's question. */
  async send(): Promise<void> {
    if (this.s.status !== "editing") return;
    if (this.stt) await this.stopMic();
    const text = this.s.text.trim();
    if (!text) return;
    const gen = ++this.gen;
    this.state.patch({ status: "proposing", error: null, done: null, summary: null, changes: [] });
    let proposal: InterestProposal;
    try {
      proposal = await this.deps.propose(text);
    } catch (err) {
      if (gen !== this.gen) return;
      this.state.patch({ status: "editing", error: `${why(err, "work that out")} Your words are still here; try again.` });
      return;
    }
    if (gen !== this.gen) return;
    if (proposal.error) {
      // The model failed (HTTP 200): the server's apology as the message, the words kept.
      this.state.patch({ status: "editing", error: proposal.summary || "Couldn't work that out just now. Try again." });
      return;
    }
    if (proposal.changes.length === 0) {
      this.state.patch({ status: "editing", summary: proposal.summary || "I couldn't tell what to change. Try again?" });
      return;
    }
    this.state.patch({ status: "review", summary: proposal.summary, changes: proposal.changes });
  }

  /** Drop one proposed change before applying. */
  removeChange(index: number): void {
    if (this.s.status !== "review") return;
    this.state.patch({ changes: this.s.changes.filter((_, i) => i !== index) });
  }

  async apply(): Promise<void> {
    if (this.s.status !== "review" || this.s.changes.length === 0) return;
    const gen = ++this.gen;
    this.state.patch({ status: "applying", error: null });
    let interests: Interest[];
    try {
      interests = await this.deps.apply(this.s.changes);
    } catch (err) {
      if (gen !== this.gen) return;
      this.state.patch({ status: "review", error: `${why(err, "save those changes")} Try again.` });
      return;
    }
    if (gen !== this.gen) return;
    this.deps.onApplied(interests);
    this.state.set({ ...EMPTY, done: "Done. Your interests are updated." });
  }

  /** Discard everything: the words and any proposal. */
  cancel(): void {
    this.gen++;
    this.dispose();
    this.state.set({ ...EMPTY });
  }

  /** On unmount: stop the mic. */
  dispose(): void {
    this.stt?.abort();
    this.stt = null;
    if (this.s.listening) this.state.patch({ listening: false });
  }
}

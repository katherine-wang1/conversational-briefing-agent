import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { FeedbackCreated, FeedbackRequest } from "../contracts/api";
import { ApiError } from "./api";
import { cueShown, FeedbackDraft, markCueShown, type FeedbackContext, type SttLike } from "./feedback";

const ctx: FeedbackContext = { moment: "brief_end", brief_id: "br_1", session_id: "se_1", story_ref: null };
const created: FeedbackCreated = { id: "fb_1", topic: null, created_at: "2026-11-30T07:40:00Z" };

/** A speech recogniser the test drives: say() is an interim result, finish() makes it final. */
class FakeStt implements SttLike {
  error: string | null = null;
  started = false;
  aborted = false;
  heard = "";
  constructor(private onText: (t: string) => void) {}
  start() {
    this.started = true;
  }
  say(t: string) {
    this.heard = t;
    this.onText(t);
  }
  async finish() {
    return this.heard;
  }
  abort() {
    this.aborted = true;
  }
}

function setup(post: (b: FeedbackRequest) => Promise<FeedbackCreated> = async () => created, speech = true) {
  const sent: FeedbackRequest[] = [];
  const onClose = vi.fn();
  let stt: FakeStt | null = null;
  const draft = new FeedbackDraft(ctx, {
    post: (b) => {
      sent.push(b);
      return post(b);
    },
    makeStt: speech ? (onText) => (stt = new FakeStt(onText)) : null,
    onClose,
    confirmMs: 1000,
  });
  return { draft, sent, onClose, stt: () => stt! };
}

describe("feedback sheet draft", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("typed feedback is sent as 'typed' with the moment and ids, confirms, then closes", async () => {
    const { draft, sent, onClose } = setup();
    draft.setText("  The transitions felt forced ");
    await draft.send();
    expect(sent).toEqual([
      { text: "The transitions felt forced", brief_id: "br_1", session_id: "se_1", source: "typed", moment: "brief_end", story_ref: null },
    ]);
    expect(draft.state.get().status).toBe("sent");
    expect(onClose).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1000);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("spoken feedback shows the live transcript, stays editable and is sent as 'button'", async () => {
    const { draft, sent, stt } = setup();
    draft.startMic();
    expect(draft.state.get().listening).toBe(true);
    stt().say("too much about");
    expect(draft.state.get().text).toBe("too much about");
    stt().say("too much about funding rounds");
    await draft.stopMic();
    expect(draft.state.get()).toMatchObject({ listening: false, text: "too much about funding rounds", usedSpeech: true });
    draft.setText("Too much about funding rounds.");
    await draft.send();
    expect(sent[0]).toMatchObject({ text: "Too much about funding rounds.", source: "button" });
  });

  it("Send while listening stops the mic first and keeps what was said", async () => {
    const { draft, sent, stt } = setup();
    draft.setText("Good brief.");
    draft.startMic();
    stt().say("but the last story dragged");
    await draft.send();
    expect(sent[0]).toMatchObject({ text: "Good brief. but the last story dragged", source: "button" });
  });

  it("does not send empty text", async () => {
    const { draft, sent } = setup();
    draft.setText("   ");
    await draft.send();
    expect(sent).toHaveLength(0);
    expect(draft.state.get().status).toBe("editing");
  });

  it("on failure keeps the text and shows an error; a retry can succeed", async () => {
    let fail = true;
    const { draft, sent, onClose } = setup(async () => {
      if (fail) throw new ApiError(503, "down");
      return created;
    });
    draft.setText("Answers were great");
    await draft.send();
    expect(draft.state.get()).toMatchObject({ status: "error", text: "Answers were great" });
    expect(draft.state.get().error).toMatch(/503/);
    vi.advanceTimersByTime(5000);
    expect(onClose).not.toHaveBeenCalled();
    fail = false;
    await draft.send();
    expect(sent).toHaveLength(2);
    expect(draft.state.get().status).toBe("sent");
  });

  it("a network error says the server can't be reached", async () => {
    const { draft } = setup(async () => {
      throw new TypeError("Failed to fetch");
    });
    draft.setText("x");
    await draft.send();
    expect(draft.state.get().error).toMatch(/Couldn't reach the server/);
  });

  it("Cancel closes without sending and stops the mic", async () => {
    const { draft, sent, onClose, stt } = setup();
    draft.startMic();
    stt().say("hmm");
    draft.cancel();
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(stt().aborted).toBe(true);
    expect(sent).toHaveLength(0);
    draft.cancel();
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("works text-only where the browser has no speech recognition", () => {
    const { draft } = setup(undefined, false);
    expect(draft.canSpeak).toBe(false);
    draft.startMic();
    expect(draft.state.get().listening).toBe(false);
  });
});

describe("brief-end cue memory", () => {
  it("remembers per brief", () => {
    localStorage.clear();
    expect(cueShown("br_a")).toBe(false);
    markCueShown("br_a");
    expect(cueShown("br_a")).toBe(true);
    expect(cueShown("br_b")).toBe(false);
  });

  it("survives storage that throws", () => {
    const get = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("denied");
    });
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("denied");
    });
    expect(cueShown("br_a")).toBe(false);
    expect(() => markCueShown("br_a")).not.toThrow();
    get.mockRestore();
    set.mockRestore();
  });
});

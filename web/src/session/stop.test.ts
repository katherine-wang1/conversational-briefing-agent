import { describe, expect, it, vi } from "vitest";
import type { AudioOutput } from "../audio/output";
import { DEFAULT_SETTINGS } from "../lib/settings";
import { Conversation, type ConvState } from "./conversation";
import { isStopCommand, routePausesPlayback, stopControl } from "./stop";

const base = { pendingResume: null, interruptedAt: null, held: false };

describe("stopControl", () => {
  it("pauses the brief while it plays, stops answers, listening and thinking", () => {
    expect(stopControl({ ...base, phase: "playing" }, true)).toMatchObject({ action: "pause", label: "Pause" });
    expect(stopControl({ ...base, phase: "answering" }, true)).toMatchObject({ action: "stop", aria: "Stop talking" });
    expect(stopControl({ ...base, phase: "thinking" }, true)?.action).toBe("stop");
    expect(stopControl({ ...base, phase: "listening" }, true)).toMatchObject({ action: "stop", aria: "Stop listening" });
  });

  it("offers Resume after a stop, even with auto-resume on", () => {
    expect(stopControl({ ...base, phase: "paused", pendingResume: "s3", held: true }, true)).toMatchObject({
      action: "resume",
      aria: "Resume the brief",
    });
    expect(stopControl({ ...base, phase: "paused", pendingResume: "s3" }, false)?.action).toBe("resume");
  });

  it("can still pause during the short gap before an auto-resume", () => {
    expect(stopControl({ ...base, phase: "paused", pendingResume: "s3" }, true)?.action).toBe("pause");
  });

  it("shows nothing when there is nothing to stop or resume", () => {
    for (const phase of ["idle", "ready", "open_floor", "ended"] as const)
      expect(stopControl({ ...base, phase }, true)).toBeNull();
    expect(stopControl({ ...base, phase: "paused", held: true }, true)).toBeNull();
  });
});

describe("routePausesPlayback", () => {
  it("pauses for the menu and the other pages, not the drive screen or the brief page", () => {
    for (const r of ["menu", "history", "memory", "questions", "settings"] as const) expect(routePausesPlayback(r)).toBe(true);
    expect(routePausesPlayback("today")).toBe(false);
    expect(routePausesPlayback("brief")).toBe(false);
  });
});

describe("isStopCommand", () => {
  it("recognises a bare stop or pause", () => {
    for (const t of ["stop", "Stop.", "pause", "Pause!", "okay stop", "stop it please", "pause the briefing", "please stop talking", "Stop, stop."])
      expect(isStopCommand(t), t).toBe(true);
  });

  it("leaves questions that mention stopping alone", () => {
    for (const t of ["", "why did they stop the launch?", "who funded that?", "is there a pause in hiring", "stop and tell me who funded that", "okay"])
      expect(isStopCommand(t), t).toBe(false);
  });
});

// ---- the Conversation's stop paths, with stub audio, player and socket ---------------------------

function makeConv() {
  const out = {
    onEvent: null,
    playbackRate: 1.2,
    setRate: vi.fn(),
    stop: vi.fn(),
    unlock: vi.fn(),
    el: {},
  } as unknown as AudioOutput;
  const conv = new Conversation({
    createSession: async () => ({ session_id: "s1", ws_url: "/ws" }),
    wsUrl: (u) => u,
    settings: () => ({ ...DEFAULT_SETTINGS, auto_resume: true, stt_mode: "browser" }),
    output: out,
  });
  const sent: { type: string; action?: string }[] = [];
  const player = {
    segments: [{ sid: "s0" }, { sid: "s1" }, { sid: "s2" }, { sid: "s3" }],
    pause: vi.fn(() => ({ segment_id: "s2", offset_ms: 1400 })),
    playFrom: vi.fn(),
    indexOf: (sid: string) => ["s0", "s1", "s2", "s3"].indexOf(sid),
    dispose: vi.fn(),
  };
  const internals = conv as unknown as Record<string, unknown>;
  internals.ctx = { state: "running", resume: vi.fn(), close: vi.fn(async () => {}) }; // jsdom has no AudioContext
  internals.socket = { send: (m: { type: string }) => sent.push(m), close: vi.fn(), log: [] };
  internals.player = player;
  const set = (p: Partial<ConvState>) => conv.state.patch(p);
  return { conv, out, sent, player, set, internals };
}

describe("Conversation stop / resume", () => {
  it("stop while the brief plays: paused at its sentence, held, nothing sent", () => {
    const { conv, sent, player, set } = makeConv();
    set({ phase: "playing", segmentIndex: 2 });
    conv.stop();
    expect(player.pause).toHaveBeenCalled();
    expect(conv.state.get()).toMatchObject({ phase: "paused", held: true, pendingResume: "s2" });
    expect(sent).toEqual([]);
  });

  it("stop while answering: answer audio stops, back to the interrupted sentence later", () => {
    const { conv, out, sent, set } = makeConv();
    set({ phase: "answering", segmentIndex: 1, interruptedAt: { segment_id: "s1", offset_ms: 300 } });
    conv.stop();
    expect(out.stop).toHaveBeenCalled();
    expect(conv.state.get()).toMatchObject({ phase: "paused", held: true, pendingResume: "s1", interruptedAt: null });
    expect(sent).toEqual([]);
  });

  it("resume after a stop plays the brief from the paused sentence", () => {
    const { conv, sent, player, set } = makeConv();
    set({ phase: "playing", segmentIndex: 2 });
    conv.stop();
    conv.resume();
    expect(sent).toEqual([{ type: "control", action: "resume" }]);
    expect(player.playFrom).toHaveBeenCalledWith(2, 0);
    expect(conv.state.get()).toMatchObject({ phase: "playing", held: false });
  });

  it("headphones pause is the stop control; play then resumes", () => {
    const { conv, player, set } = makeConv();
    set({ phase: "playing", segmentIndex: 2 });
    conv.mediaPause();
    expect(conv.state.get()).toMatchObject({ phase: "paused", held: true });
    conv.mediaPlay();
    expect(player.playFrom).toHaveBeenCalledWith(2, 0);
    expect(conv.state.get().phase).toBe("playing");
  });

  it("a server resume_brief after a stop does not restart the brief", () => {
    const { conv, player, set, internals } = makeConv();
    set({ phase: "answering", interruptedAt: { segment_id: "s1", offset_ms: 0 } });
    conv.stop();
    (internals.onServer as (m: unknown) => void).call(conv, { type: "resume_brief", segment_id: "s1" });
    expect(player.playFrom).not.toHaveBeenCalled();
    expect(conv.state.get()).toMatchObject({ phase: "paused", held: true });
  });

  it("saying 'stop' while listening is handled locally, not sent as a question", async () => {
    const { conv, sent, set, internals } = makeConv();
    set({ phase: "listening", interruptedAt: { segment_id: "s2", offset_ms: 800 }, speechDetected: true });
    internals.stt = { finish: async () => "Stop.", abort: vi.fn(), error: null };
    conv.finishListeningNow();
    await vi.waitFor(() => expect(conv.state.get().phase).toBe("paused"));
    expect(conv.state.get()).toMatchObject({ held: true, pendingResume: "s2" });
    expect(sent.filter((m) => m.type === "utterance")).toEqual([]);
    expect(conv.state.get().transcript).toEqual([]);
  });

  it("a real question while listening is still sent", async () => {
    const { conv, sent, set, internals } = makeConv();
    set({ phase: "listening", interruptedAt: { segment_id: "s2", offset_ms: 800 }, speechDetected: true });
    internals.stt = { finish: async () => "why did they stop the launch?", abort: vi.fn(), error: null };
    conv.finishListeningNow();
    await vi.waitFor(() => expect(sent.some((m) => m.type === "utterance")).toBe(true));
    expect(conv.state.get().phase).toBe("thinking");
  });
});

import { describe, expect, it } from "vitest";
import { talkView } from "./talkView";

const base = { speechDetected: false, pendingResume: null, interruptedAt: null, segmentIndex: 0 };

describe("drive screen states", () => {
  it("shows nothing but the orb while the brief plays", () => {
    const v = talkView({ ...base, phase: "playing" }, true, true);
    expect(v).toMatchObject({ state: "playing", parked: false, hint: "", aria: "Tap to ask a question" });
  });

  it("has distinct listening, thinking, speaking and resuming looks", () => {
    expect(talkView({ ...base, phase: "listening" }, true, true)).toMatchObject({ state: "listening", hearing: false });
    expect(talkView({ ...base, phase: "listening", speechDetected: true }, true, true).hearing).toBe(true);
    expect(talkView({ ...base, phase: "thinking" }, true, true).state).toBe("thinking");
    expect(talkView({ ...base, phase: "answering" }, true, true).state).toBe("speaking");
    expect(talkView({ ...base, phase: "paused", pendingResume: "s3" }, true, true)).toMatchObject({
      state: "playing",
      parked: false,
    });
    // without auto-resume a pause waits for the user and offers to resume
    expect(talkView({ ...base, phase: "paused", pendingResume: "s3" }, false, true)).toMatchObject({
      parked: true,
      canResume: true,
    });
  });

  it("a hold for the feedback sheet waits for the listener even with auto-resume on", () => {
    expect(talkView({ ...base, phase: "paused", pendingResume: "s3", held: true }, true, true)).toMatchObject({
      state: "ready",
      parked: true,
      canResume: true,
    });
  });

  it("offers start / resume before the brief starts", () => {
    expect(talkView({ ...base, phase: "ready" }, true, true).hint).toBe("Tap anywhere to start");
    expect(talkView({ ...base, phase: "ready", segmentIndex: 4 }, true, true).aria).toBe("Resume today's brief");
    expect(talkView({ ...base, phase: "idle" }, true, false).hint).toBe("Getting your brief…");
  });
});

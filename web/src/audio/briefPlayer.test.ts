import { describe, expect, it } from "vitest";
import { BriefPlayer, type Position } from "./briefPlayer";
import type { AudioOutput } from "./output";

describe("BriefPlayer", () => {
  it("reports each finished segment as completed, so the server knows the brief ended", async () => {
    const results = ["ended", "error", "ended"] as const;
    let n = 0;
    const out = {
      owner: "brief",
      play: async () => results[n++],
      stop: () => {},
      positionMs: () => 0,
    } as unknown as AudioOutput;
    const segs = ["s0", "s1", "s2"].map((sid) => ({ sid, url: `/media/${sid}.wav`, duration_ms: 1234.5 }));
    const pos: Position[] = [];
    const ended = new Promise<void>((resolve) => {
      const p = new BriefPlayer(out, segs, { onPosition: (x) => pos.push(x), onEnded: resolve }, (u) => u, 60_000);
      p.preload = () => Promise.resolve(null);
      p.playFrom(0);
    });
    await ended;
    expect(pos.filter((x) => x.completed)).toEqual([
      { segment_id: "s0", offset_ms: 1235, completed: true },
      { segment_id: "s2", offset_ms: 1235, completed: true },
    ]);
  });
});


describe("story recordings (one segment covers several sentences)", () => {
  const seg = { sid: "s2", url: "u", duration_ms: 9000, story_ref: "a", covers: ["s3", "s4"], starts_ms: [1200, 4000, 7000] };

  it("maps an offset in the recording to the sentence playing then", () => {
    expect(BriefPlayer.sentenceAt(seg, 500)).toEqual({ segment_id: "s2", offset_ms: 500 });
    expect(BriefPlayer.sentenceAt(seg, 4500)).toEqual({ segment_id: "s3", offset_ms: 500 });
    expect(BriefPlayer.sentenceAt(seg, 8000)).toEqual({ segment_id: "s4", offset_ms: 1000 });
    expect(BriefPlayer.sentenceAt({ sid: "s9", url: "u", duration_ms: 1 }, 300)).toEqual({ segment_id: "s9", offset_ms: 300 });
  });

  it("locates a covered sentence inside its recording", () => {
    const out = { play: async () => "ended" } as unknown as AudioOutput;
    const p = new BriefPlayer(out, [{ sid: "s0", url: "u0", duration_ms: 1 }, seg]);
    expect(p.locate("s3")).toEqual({ index: 1, offsetMs: 4000 });
    expect(p.locate("s2")).toEqual({ index: 1, offsetMs: 0 });
    expect(p.locate("s0")).toEqual({ index: 0, offsetMs: 0 });
    expect(p.locate("nope")).toBeNull();
  });
});

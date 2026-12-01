// @vitest-environment node
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import WebSocket from "ws";
import { BRIEF_ID } from "./fixtures.mjs";
import { startMockServer, validateClientMessage } from "./server.mjs";

describe("validateClientMessage", () => {
  it("accepts contract-shaped frames", () => {
    expect(validateClientMessage({ type: "hello", session_id: "s", client: { stt: "browser" } })).toBeNull();
    expect(validateClientMessage({ type: "playback", segment_id: "s1", offset_ms: 1400 })).toBeNull();
    expect(validateClientMessage({ type: "interrupt", segment_id: null, offset_ms: 0 })).toBeNull();
    expect(validateClientMessage({ type: "control", action: "resume" })).toBeNull();
    expect(validateClientMessage({ type: "debug_subscribe", enabled: true })).toBeNull();
  });

  it("rejects unknown fields, missing fields and bad values", () => {
    expect(validateClientMessage({ type: "playback", segment_id: "s1", offset_ms: 1, extra: 1 })).toMatch(/unknown/);
    expect(validateClientMessage({ type: "utterance" })).toMatch(/missing/);
    expect(validateClientMessage({ type: "control", action: "rewind" })).toMatch(/bad action/);
    expect(validateClientMessage({ type: "playback", segment_id: "s1", offset_ms: 1.5 })).toMatch(/int/);
  });
});

describe("mock session server", () => {
  let srv;
  const port = 8811;
  beforeAll(async () => {
    srv = await startMockServer({ port, audioScale: 0.1, answerDelayMs: 10, quiet: true });
  });
  afterAll(() => srv.close());

  it("serves today's brief with a manifest and fake mp3 audio", async () => {
    const headers = { Authorization: "Bearer dev" };
    const today = await (await fetch(`http://localhost:${port}/api/briefs/today`, { headers })).json();
    expect(today.status).toBe("ready");
    expect(today.manifest.segments.length).toBe(today.script.sentences.length);
    const audio = await fetch(`http://localhost:${port}${today.manifest.segments[0].url}`);
    expect(audio.headers.get("content-type")).toBe("audio/mpeg");
    const bytes = new Uint8Array(await audio.arrayBuffer());
    expect(bytes.length).toBeGreaterThan(100);
  });

  it("requires a bearer token on /api", async () => {
    expect((await fetch(`http://localhost:${port}/api/me`)).status).toBe(401);
  });

  it("runs interrupt -> utterance -> answer -> resume_brief", async () => {
    const ws = new WebSocket(`ws://localhost:${port}/ws/session/test-1?token=dev`);
    const got = [];
    await new Promise((r) => ws.on("open", r));
    const done = new Promise((resolve) =>
      ws.on("message", (raw) => {
        const m = JSON.parse(String(raw));
        got.push(m);
        if (m.type === "resume_brief") resolve();
      }),
    );
    const send = (m) => ws.send(JSON.stringify(m));
    send({ type: "hello", session_id: "test-1", client: { stt: "browser", tts: "server" } });
    send({ type: "control", action: "play" });
    send({ type: "playback", segment_id: "s2", offset_ms: 900 });
    send({ type: "interrupt", segment_id: "s2", offset_ms: 1200 });
    send({ type: "utterance", text: "who funded that?", stt: "browser", end_of_speech_ts: Date.now() / 1000 });
    await done;
    ws.close();
    const states = got.filter((m) => m.type === "state").map((m) => m.state);
    expect(states).toEqual(["READY", "PLAYING_BRIEF", "LISTENING", "THINKING", "SPEAKING_ANSWER"]);
    const chunks = got.filter((m) => m.type === "tts_chunk");
    expect(chunks.length).toBe(2);
    expect(chunks.map((c) => c.seq)).toEqual([0, 1]);
    expect(got.at(-1)).toEqual({ type: "resume_brief", segment_id: "s2" });
    expect(got.some((m) => m.type === "error")).toBe(false);
    expect(got.some((m) => m.type === "debug")).toBe(false); // not subscribed
    const answer = got.find((m) => m.type === "transcript" && m.role === "agent");
    expect(answer.sources[0]).toMatchObject({ source: "Northwind blog", url: expect.stringMatching(/^https:/) });
  });

  it("sends debug events after debug_subscribe", async () => {
    const ws = new WebSocket(`ws://localhost:${port}/ws/session/test-3?token=dev`);
    const got = [];
    await new Promise((r) => ws.on("open", r));
    const done = new Promise((resolve) =>
      ws.on("message", (raw) => {
        const m = JSON.parse(String(raw));
        got.push(m);
        if (m.type === "state" && m.state === "OPEN_FLOOR") resolve();
      }),
    );
    const send = (m) => ws.send(JSON.stringify(m));
    send({ type: "hello", session_id: "test-3", client: {} });
    send({ type: "debug_subscribe", enabled: true });
    send({ type: "utterance", text: "anything new?", stt: "browser" });
    await done;
    ws.close();
    const kinds = got.filter((m) => m.type === "debug").map((m) => m.kind);
    expect(kinds).toEqual(expect.arrayContaining(["info", "heard", "state", "model", "speak"]));
  });

  it("stores feedback (POST /api/feedback) and lists it newest first (GET)", async () => {
    const headers = { Authorization: "Bearer dev", "Content-Type": "application/json" };
    const post = (body) => fetch(`http://localhost:${port}/api/feedback`, { method: "POST", headers, body: JSON.stringify(body) });
    const { session_id } = await (await fetch(`http://localhost:${port}/api/sessions`, { method: "POST", headers, body: "{}" })).json();
    const r1 = await post({ text: "  The transitions felt forced  ", source: "button", moment: "brief_end", brief_id: BRIEF_ID });
    expect(r1.status).toBe(201);
    expect(await r1.json()).toEqual({ id: expect.stringMatching(/^fb_/), topic: "brief_writing", created_at: expect.any(String) });
    const r2 = await post({ text: "Too long today", source: "typed", moment: "anytime", session_id, story_ref: null });
    expect(r2.status).toBe(201);
    expect((await post({ text: "No source or moment" })).status).toBe(201); // defaults: button, anytime
    expect((await post({ text: "   ", source: "button", moment: "anytime" })).status).toBe(422);
    expect((await post({ text: "x".repeat(4001), source: "button", moment: "anytime" })).status).toBe(422);
    expect((await post({ text: "hi", source: "shout", moment: "anytime" })).status).toBe(422);
    expect((await post({ text: "hi", source: "button", moment: "later" })).status).toBe(422);
    expect((await post({ text: "hi", source: "button", moment: "anytime", mood: "meh" })).status).toBe(422);
    const gone = await post({ text: "hi", source: "button", moment: "anytime", brief_id: "br_rebuilt" });
    expect([gone.status, (await gone.json()).detail]).toEqual([404, "brief_not_found"]);
    const noSession = await post({ text: "hi", source: "button", moment: "anytime", session_id: "se_gone" });
    expect([noSession.status, (await noSession.json()).detail]).toEqual([404, "session_not_found"]);

    const all = await (await fetch(`http://localhost:${port}/api/feedback`, { headers })).json();
    expect(all.feedback.map((f) => f.text)).toEqual(["No source or moment", "Too long today", "The transitions felt forced"]);
    expect(all.feedback[0]).toMatchObject({ source: "button", moment: "anytime" });
    expect(all.feedback[1]).toMatchObject({ source: "typed", moment: "anytime", topic: "length", session_id, story_ref: null, brief_id: BRIEF_ID });
    const one = await (await fetch(`http://localhost:${port}/api/feedback?brief_id=${BRIEF_ID}`, { headers })).json();
    expect(one.feedback).toHaveLength(3);
    expect((await (await fetch(`http://localhost:${port}/api/feedback?brief_id=other`, { headers })).json()).feedback).toEqual([]);
    expect(Object.keys(one.feedback[0]).sort()).toEqual(
      ["brief_id", "created_at", "id", "moment", "session_id", "source", "story_ref", "text", "topic"],
    );
  });

  it("proposes interest changes without saving, then applies the kept ones", async () => {
    const headers = { Authorization: "Bearer dev", "Content-Type": "application/json" };
    const post = (path, body) => fetch(`http://localhost:${port}${path}`, { method: "POST", headers, body: JSON.stringify(body) });
    const list = async () => (await (await fetch(`http://localhost:${port}/api/memory/interests`, { headers })).json()).interests;
    const before = await list();

    const res = await post("/api/memory/interests/propose", { text: "Drop batteries, more on agent memory, add Enterprise AI startups" });
    expect(res.status).toBe(200);
    const { changes, summary } = await res.json();
    expect(changes.map((c) => [c.op, c.label])).toEqual([
      ["remove", "grid-scale batteries"],
      ["more", "agent memory and long context"],
      ["add", "Enterprise AI startups"],
    ]);
    expect(changes[1]).toMatchObject({ interest_id: "i1", before: 1.2, after: 1.4 });
    expect(changes[2].after).toBeGreaterThanOrEqual(0.5);
    expect(summary).toMatch(/^I'll drop grid-scale batteries/);
    expect(await list()).toEqual(before);

    const unclear = await (await post("/api/memory/interests/propose", { text: "hmm" })).json();
    expect(unclear.changes).toEqual([]);
    expect(unclear.summary).toMatch(/not sure/);
    expect((await post("/api/memory/interests/propose", { text: " " })).status).toBe(422);
    const failed = await post("/api/memory/interests/propose", { text: "mock-fail drop batteries" });
    expect(failed.status).toBe(200);
    expect(await failed.json()).toMatchObject({ changes: [], error: "model_failed" });
    expect((await post("/api/memory/interests/apply", { changes: [{ op: "explode", label: "x" }] })).status).toBe(422);

    expect(changes[2]).toMatchObject({ before: null, subtopic: "other", entity: null });
    expect(changes[0].after).toBeNull();
    const applied = await (await post("/api/memory/interests/apply", { changes: [changes[0], changes[2]] })).json();
    expect(applied.applied).toHaveLength(2);
    expect(applied.interests.find((i) => i.label === "Enterprise AI startups").id).toMatch(/^i_/);
    const labels = applied.interests.map((i) => i.label);
    expect(labels).not.toContain("grid-scale batteries");
    expect(labels).toContain("Enterprise AI startups");
    expect(applied.interests.find((i) => i.id === "i1").weight).toBe(1.2);
    expect(applied.interests.find((i) => i.label === "Enterprise AI startups")).toMatchObject({ source: "explicit", kind: "topic" });
    expect(await list()).toEqual(applied.interests);
  });

  it("answers a bad frame with an error", async () => {
    const ws = new WebSocket(`ws://localhost:${port}/ws/session/test-2`);
    await new Promise((r) => ws.on("open", r));
    const msg = new Promise((r) => ws.once("message", (raw) => r(JSON.parse(String(raw)))));
    ws.send(JSON.stringify({ type: "playback", segment_id: "s1", offset_ms: 1, bogus: true }));
    expect(await msg).toMatchObject({ type: "error", code: "bad_message" });
    ws.close();
  });
});

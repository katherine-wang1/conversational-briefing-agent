import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, feedbackBody, resolveWsUrl } from "./api";

function stubFetch(status: number, body: unknown) {
  const calls: { url: string; init: RequestInit }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit) => {
      calls.push({ url, init });
      return new Response(JSON.stringify(body), { status });
    }),
  );
  return calls;
}

describe("feedback API client", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("posts the contract body: trimmed text, unknown ids left out", async () => {
    const calls = stubFetch(201, { id: "fb_1", topic: "brief_writing", created_at: "2026-11-30T07:40:00Z" });
    const created = await api.postFeedback({
      text: "  The transitions felt forced \n",
      brief_id: "br_1",
      session_id: null,
      source: "button",
      moment: "brief_end",
      story_ref: undefined,
    });
    expect(created).toEqual({ id: "fb_1", topic: "brief_writing", created_at: "2026-11-30T07:40:00Z" });
    expect(calls[0].url).toBe("/api/feedback");
    expect(calls[0].init.method).toBe("POST");
    expect((calls[0].init.headers as Record<string, string>)["Content-Type"]).toBe("application/json");
    expect(JSON.parse(String(calls[0].init.body))).toEqual({
      text: "The transitions felt forced",
      brief_id: "br_1",
      source: "button",
      moment: "brief_end",
    });
  });

  it("keeps every optional field that is known", () => {
    expect(
      feedbackBody({ text: "x", brief_id: "b", session_id: "s", story_ref: "st_2", source: "typed", moment: "anytime" }),
    ).toEqual({ text: "x", brief_id: "b", session_id: "s", story_ref: "st_2", source: "typed", moment: "anytime" });
  });

  it("raises ApiError with the status on failure", async () => {
    stubFetch(422, { detail: "text must be 1-4000 characters" });
    const err = await api.postFeedback({ text: "x", source: "typed", moment: "anytime" }).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(422);
  });

  it("on 404 (brief or session gone) retries once without brief_id and session_id", async () => {
    const calls: { body: unknown }[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init: RequestInit) => {
        calls.push({ body: JSON.parse(String(init.body)) });
        return calls.length === 1
          ? new Response(JSON.stringify({ detail: "brief_not_found" }), { status: 404 })
          : new Response(JSON.stringify({ id: "fb_2", topic: null, created_at: "t" }), { status: 201 });
      }),
    );
    const created = await api.postFeedback({
      text: "x",
      brief_id: "br_old",
      session_id: "se_old",
      story_ref: "st_1",
      source: "button",
      moment: "anytime",
    });
    expect(created.id).toBe("fb_2");
    expect(calls.map((c) => c.body)).toEqual([
      { text: "x", brief_id: "br_old", session_id: "se_old", story_ref: "st_1", source: "button", moment: "anytime" },
      { text: "x", story_ref: "st_1", source: "button", moment: "anytime" },
    ]);
  });

  it("does not retry a 404 when no ids were sent, nor other errors", async () => {
    const calls = stubFetch(404, { detail: "not found" });
    await expect(api.postFeedback({ text: "x", source: "typed", moment: "anytime" })).rejects.toBeInstanceOf(ApiError);
    expect(calls).toHaveLength(1);
    const calls2 = stubFetch(422, { detail: "bad" });
    await expect(api.postFeedback({ text: "x", brief_id: "b", source: "typed", moment: "anytime" })).rejects.toBeInstanceOf(ApiError);
    expect(calls2).toHaveLength(1);
  });

  it("lists feedback, all of it or one brief's", async () => {
    const row = {
      id: "fb_1",
      text: "Too long",
      source: "typed",
      moment: "anytime",
      topic: "length",
      brief_id: "br 1",
      session_id: null,
      story_ref: null,
      created_at: "2026-11-30T07:40:00Z",
    };
    let calls = stubFetch(200, { feedback: [row] });
    expect(await api.listFeedback("br 1")).toEqual([row]);
    expect(calls[0].url).toBe("/api/feedback?brief_id=br%201");
    expect(calls[0].init.method).toBe("GET");
    calls = stubFetch(200, { feedback: [] });
    expect(await api.listFeedback()).toEqual([]);
    expect(calls[0].url).toBe("/api/feedback");
  });
});

describe("resolveWsUrl", () => {
  const origin = "https://abc.trycloudflare.com";
  it("same-origin mode uses the page origin, whatever host the backend put in ws_url", () => {
    const g = globalThis as unknown as { window?: unknown };
    const prev = g.window;
    g.window = { location: { origin } };
    try {
      expect(resolveWsUrl("ws://localhost:8000/ws/session/se_1", "tok", "")).toBe(
        "wss://abc.trycloudflare.com/ws/session/se_1?token=tok",
      );
      expect(resolveWsUrl("/ws/session/se_1", null, "")).toBe("wss://abc.trycloudflare.com/ws/session/se_1");
    } finally {
      g.window = prev;
    }
  });
  it("with an API base, an absolute ws_url is used as given", () => {
    expect(resolveWsUrl("wss://api.example.com/ws/session/se_1", "t", "https://api.example.com")).toBe(
      "wss://api.example.com/ws/session/se_1?token=t",
    );
    expect(resolveWsUrl("/ws/session/se_1", null, "http://localhost:8000")).toBe("ws://localhost:8000/ws/session/se_1");
  });
});

describe("interests propose / apply client", () => {
  afterEach(() => vi.unstubAllGlobals());
  const change = { op: "remove" as const, interest_id: "int_1", label: "robotics", kind: "topic" as const, before: 0.9, after: null };

  it("posts the trimmed text to propose and returns changes and summary", async () => {
    const calls = stubFetch(200, { changes: [change], summary: "I'll drop robotics." });
    const p = await api.proposeInterestChanges("  drop robotics \n");
    expect(calls[0].url).toBe("/api/memory/interests/propose");
    expect(calls[0].init.method).toBe("POST");
    expect(JSON.parse(String(calls[0].init.body))).toEqual({ text: "drop robotics" });
    expect(p).toEqual({ changes: [change], summary: "I'll drop robotics." });
  });

  it("treats a missing changes list as no changes", async () => {
    stubFetch(200, { summary: "What should I change?" });
    expect(await api.proposeInterestChanges("hmm")).toEqual({ changes: [], summary: "What should I change?" });
  });

  it("posts the changes to apply and returns the new interest list", async () => {
    const interests = [
      { id: "int_2", label: "enterprise AI", subtopic: "other", kind: "topic", weight: 0.6, confidence: 0.5, explicit_pin: false, source: "explicit" },
    ];
    const calls = stubFetch(200, { interests, applied: [change] });
    expect(await api.applyInterestChanges([change])).toEqual(interests);
    expect(calls[0].url).toBe("/api/memory/interests/apply");
    expect(JSON.parse(String(calls[0].init.body))).toEqual({ changes: [change] });
  });

  it("passes a model failure's error through", async () => {
    stubFetch(200, { changes: [], summary: "Sorry.", error: "model_unavailable" });
    expect(await api.proposeInterestChanges("drop robotics")).toEqual({ changes: [], summary: "Sorry.", error: "model_unavailable" });
  });

  it("raises ApiError on failure", async () => {
    stubFetch(500, { detail: "model down" });
    const err = await api.proposeInterestChanges("drop robotics").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(500);
  });
});

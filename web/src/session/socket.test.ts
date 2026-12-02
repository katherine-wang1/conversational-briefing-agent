import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SessionSocket } from "./socket";

class FakeWs {
  static OPEN = 1;
  static made: FakeWs[] = [];
  readyState = 0;
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: unknown }) => void) | null = null;
  onclose: ((e: { code: number; reason: string }) => void) | null = null;
  constructor(readonly url: string) {
    FakeWs.made.push(this);
  }
  send() {}
  close() {}
}

describe("SessionSocket reconnects", () => {
  const real = globalThis.WebSocket;
  beforeEach(() => {
    vi.useFakeTimers();
    FakeWs.made = [];
    (globalThis as unknown as { WebSocket: unknown }).WebSocket = FakeWs;
  });
  afterEach(() => {
    vi.useRealTimers();
    (globalThis as unknown as { WebSocket: unknown }).WebSocket = real;
  });

  const make = (onGone = vi.fn()) => {
    const s = new SessionSocket("/ws/session/x", () => ({ type: "hello", session_id: "x", client: {} }), {
      onMessage: () => {},
      onGone,
    });
    s.connect();
    return { s, onGone };
  };

  it("stops for good when the session is gone (brief rebuilt) and says so once", () => {
    const { onGone } = make();
    FakeWs.made[0].onclose?.({ code: 4404, reason: "unknown session" });
    vi.advanceTimersByTime(60_000);
    expect(FakeWs.made).toHaveLength(1); // no retries
    expect(onGone).toHaveBeenCalledWith(4404, "unknown session");
  });

  it("still reconnects after an ordinary drop", () => {
    const { onGone } = make();
    FakeWs.made[0].onclose?.({ code: 1006, reason: "" });
    vi.advanceTimersByTime(1_000);
    expect(FakeWs.made).toHaveLength(2);
    expect(onGone).not.toHaveBeenCalled();
  });
});

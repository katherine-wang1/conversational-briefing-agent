import { act, createElement, StrictMode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../lib/api";
import { FeedbackSheet } from "./FeedbackSheet";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const ctx = { moment: "anytime" as const, brief_id: "br_1", session_id: null, story_ref: "st_2" };
let host: HTMLDivElement;
let root: Root;

const q = (id: string) => host.querySelector<HTMLElement>(`[data-testid="${id}"]`);

function type(text: string) {
  const ta = q("feedback-text") as HTMLTextAreaElement;
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!;
  act(() => {
    setter.call(ta, text);
    ta.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

async function click(id: string) {
  await act(async () => {
    q(id)!.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
}

function mount(onClose = vi.fn()) {
  // StrictMode, like main.tsx: effects mount, unmount and mount again.
  act(() => root.render(createElement(StrictMode, null, createElement(FeedbackSheet, { ctx, onClose }))));
  return onClose;
}

describe("<FeedbackSheet>", () => {
  beforeEach(() => {
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
  });
  afterEach(() => {
    act(() => root.unmount());
    host.remove();
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("is text-only without speech recognition; Send is off until there is text", () => {
    mount();
    expect(q("feedback-sheet")!.textContent).toContain("How was today's brief?");
    expect(q("feedback-mic")).toBeNull();
    expect((q("feedback-send") as HTMLButtonElement).disabled).toBe(true);
    type("Loved the robotics story");
    expect((q("feedback-send") as HTMLButtonElement).disabled).toBe(false);
  });

  it("sends typed feedback, shows 'Got it, thanks', then closes", async () => {
    vi.useFakeTimers();
    const post = vi.spyOn(api, "postFeedback").mockResolvedValue({ id: "fb_1", topic: "story_choice", created_at: "" });
    const onClose = mount();
    type("Loved the robotics story");
    await click("feedback-send");
    expect(post).toHaveBeenCalledWith({
      text: "Loved the robotics story",
      brief_id: "br_1",
      session_id: null,
      source: "typed",
      moment: "anytime",
      story_ref: "st_2",
    });
    expect(q("feedback-sent")!.textContent).toBe("Got it, thanks.");
    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("keeps the text and shows an error when sending fails", async () => {
    vi.spyOn(api, "postFeedback").mockRejectedValue(new ApiError(500, "boom"));
    const onClose = mount();
    type("The answers ran long");
    await click("feedback-send");
    expect((q("feedback-text") as HTMLTextAreaElement).value).toBe("The answers ran long");
    expect(host.querySelector('[role="alert"]')!.textContent).toMatch(/Couldn't send that \(500\)/);
    expect(onClose).not.toHaveBeenCalled();
  });

  it("Cancel closes without sending", async () => {
    const post = vi.spyOn(api, "postFeedback");
    const onClose = mount();
    type("never mind");
    await click("feedback-cancel");
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(post).not.toHaveBeenCalled();
  });
});

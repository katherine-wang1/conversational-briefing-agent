import { act, createElement, StrictMode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { InterestChange } from "../contracts/api";
import { api, ApiError } from "../lib/api";
import { describeChange, InterestEditDraft, weightLevel } from "../lib/interestEdit";
import { InterestEditor } from "./InterestEditor";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const CHANGES: InterestChange[] = [
  { op: "remove", interest_id: "i2", label: "grid-scale batteries", kind: "topic", before: 0.9, after: null },
  { op: "more", interest_id: "i1", label: "agent memory", kind: "topic", before: 0.5, after: 0.9 },
  { op: "add", interest_id: null, label: "Enterprise AI startups", kind: "topic", before: null, after: 0.5 },
];
const SUMMARY = "I'll drop grid-scale batteries, give more weight to agent memory and add Enterprise AI startups.";
const NEW_LIST = [
  { id: "i1", label: "agent memory", subtopic: "x", kind: "topic" as const, weight: 0.5, confidence: 1, explicit_pin: false, source: "onboarding" as const },
];

let host: HTMLDivElement;
let root: Root;
const q = (id: string) => host.querySelector<HTMLElement>(`[data-testid="${id}"]`);
const qa = (id: string) => [...host.querySelectorAll<HTMLElement>(`[data-testid="${id}"]`)];

function type(text: string) {
  const ta = q("interest-edit-text") as HTMLTextAreaElement;
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!;
  act(() => {
    setter.call(ta, text);
    ta.dispatchEvent(new Event("input", { bubbles: true }));
  });
}
async function click(el: HTMLElement | null) {
  await act(async () => {
    el!.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
}
function mount(onApplied = vi.fn()) {
  act(() => root.render(createElement(StrictMode, null, createElement(InterestEditor, { onApplied }))));
  return onApplied;
}

describe("<InterestEditor>", () => {
  beforeEach(() => {
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
  });
  afterEach(() => {
    act(() => root.unmount());
    host.remove();
    vi.restoreAllMocks();
  });

  it("Send proposes, shows the summary and the before/after list", async () => {
    const propose = vi.spyOn(api, "proposeInterestChanges").mockResolvedValue({ changes: CHANGES, summary: SUMMARY });
    mount();
    expect((q("interest-edit-send") as HTMLButtonElement).disabled).toBe(true);
    type("drop batteries, more on agent memory, add enterprise AI startups");
    await click(q("interest-edit-send"));
    expect(propose).toHaveBeenCalledWith("drop batteries, more on agent memory, add enterprise AI startups");
    expect(q("interest-edit-summary")!.textContent).toBe(SUMMARY);
    const rows = qa("interest-change").map((r) => [
      r.querySelector(".change-op")!.textContent,
      r.querySelector(".change-label")!.textContent,
      r.querySelector(".change-weights span")!.textContent,
      r.querySelector(".change-after")!.textContent,
    ]);
    expect(rows).toEqual([
      ["Remove", "grid-scale batteries", "high", "removed"],
      ["More", "agent memory", "medium", "high"],
      ["Add", "Enterprise AI startups", "new", "medium"],
    ]);
  });

  it("removing a change then Apply sends only the rest and hands back the new list", async () => {
    vi.spyOn(api, "proposeInterestChanges").mockResolvedValue({ changes: CHANGES, summary: SUMMARY });
    const apply = vi.spyOn(api, "applyInterestChanges").mockResolvedValue(NEW_LIST);
    const onApplied = mount();
    type("drop batteries, more on agent memory, add enterprise AI startups");
    await click(q("interest-edit-send"));
    await click(qa("interest-change-remove")[1]);
    expect(qa("interest-change").map((r) => r.dataset.op)).toEqual(["remove", "add"]);
    await click(q("interest-edit-apply"));
    expect(apply).toHaveBeenCalledWith([CHANGES[0], CHANGES[2]]);
    expect(onApplied).toHaveBeenCalledWith(NEW_LIST);
    expect(q("interest-changes")).toBeNull();
    expect((q("interest-edit-text") as HTMLTextAreaElement).value).toBe("");
    expect(q("interest-edit-done")!.textContent).toMatch(/updated/);
  });

  it("Cancel discards the proposal without applying", async () => {
    vi.spyOn(api, "proposeInterestChanges").mockResolvedValue({ changes: CHANGES, summary: SUMMARY });
    const apply = vi.spyOn(api, "applyInterestChanges");
    const onApplied = mount();
    type("drop batteries");
    await click(q("interest-edit-send"));
    await click(q("interest-edit-cancel"));
    expect(apply).not.toHaveBeenCalled();
    expect(onApplied).not.toHaveBeenCalled();
    expect(q("interest-changes")).toBeNull();
    expect((q("interest-edit-text") as HTMLTextAreaElement).value).toBe("");
  });

  it("a failed propose keeps the words and shows an error", async () => {
    vi.spyOn(api, "proposeInterestChanges").mockRejectedValue(new ApiError(500, "boom"));
    mount();
    type("drop batteries");
    await click(q("interest-edit-send"));
    expect((q("interest-edit-text") as HTMLTextAreaElement).value).toBe("drop batteries");
    expect(host.querySelector('[role="alert"]')!.textContent).toMatch(/Couldn't work that out \(500\)/);
  });

  it("a model failure (200 with error) shows the apology as a message and keeps the words", async () => {
    vi.spyOn(api, "proposeInterestChanges").mockResolvedValue({
      changes: [],
      summary: "Sorry, I couldn't work that out just now.",
      error: "model_failed",
    });
    mount();
    type("drop batteries");
    await click(q("interest-edit-send"));
    expect(host.querySelector('[role="alert"]')!.textContent).toBe("Sorry, I couldn't work that out just now.");
    expect((q("interest-edit-text") as HTMLTextAreaElement).value).toBe("drop batteries");
    expect(q("interest-changes")).toBeNull();
  });

  it("sends changes back to apply exactly as propose returned them (extra fields kept)", async () => {
    const withExtras = [{ ...CHANGES[2], subtopic: "enterprise-ai", entity: null }];
    vi.spyOn(api, "proposeInterestChanges").mockResolvedValue({ changes: withExtras, summary: SUMMARY });
    const apply = vi.spyOn(api, "applyInterestChanges").mockResolvedValue(NEW_LIST);
    mount();
    type("add enterprise AI startups");
    await click(q("interest-edit-send"));
    await click(q("interest-edit-apply"));
    expect(apply).toHaveBeenCalledWith(withExtras);
  });

  it("a failed apply keeps the proposed changes and shows an error", async () => {
    vi.spyOn(api, "proposeInterestChanges").mockResolvedValue({ changes: CHANGES, summary: SUMMARY });
    vi.spyOn(api, "applyInterestChanges").mockRejectedValue(new TypeError("Failed to fetch"));
    const onApplied = mount();
    type("drop batteries");
    await click(q("interest-edit-send"));
    await click(q("interest-edit-apply"));
    expect(qa("interest-change")).toHaveLength(3);
    expect(host.querySelector('[role="alert"]')!.textContent).toMatch(/Couldn't reach the server/);
    expect(onApplied).not.toHaveBeenCalled();
  });

  it("an unclear request keeps the words and shows the question", async () => {
    vi.spyOn(api, "proposeInterestChanges").mockResolvedValue({ changes: [], summary: "What should I change?" });
    mount();
    type("hmm");
    await click(q("interest-edit-send"));
    expect(q("interest-edit-summary")!.textContent).toBe("What should I change?");
    expect(q("interest-edit-apply")).toBeNull();
    expect((q("interest-edit-text") as HTMLTextAreaElement).value).toBe("hmm");
  });
});

describe("InterestEditDraft speech", () => {
  it("shows the live transcript in the box and keeps the final words", async () => {
    let onText: (t: string) => void = () => {};
    const stt = { start: vi.fn(), finish: vi.fn(async () => "drop robotics"), abort: vi.fn(), error: null };
    const d = new InterestEditDraft({
      propose: vi.fn(),
      apply: vi.fn(),
      onApplied: vi.fn(),
      makeStt: (cb) => {
        onText = cb;
        return stt;
      },
    });
    d.setText("also");
    d.startMic();
    expect(d.state.get().listening).toBe(true);
    onText("drop rob");
    expect(d.state.get().text).toBe("also drop rob");
    await d.stopMic();
    expect(d.state.get()).toMatchObject({ listening: false, text: "also drop robotics" });
  });
});

describe("weights as words", () => {
  it("maps weights to low / medium / high", () => {
    expect([0, 0.39, 0.4, 0.5, 0.79, 0.8, 1.2].map(weightLevel)).toEqual(["low", "low", "medium", "medium", "medium", "high", "high"]);
  });

  it("describes pin and unpin", () => {
    const c = { interest_id: "i", label: "x", kind: "topic" as const, before: 0.5, after: 0.5 };
    expect(describeChange({ ...c, op: "pin" })).toMatchObject({ verb: "Pin", before: "medium", after: "medium, pinned" });
    expect(describeChange({ ...c, op: "unpin" }).after).toBe("medium, not pinned");
    expect(describeChange({ ...c, op: "less", before: 0.9, after: 0.7 })).toMatchObject({ before: "high", after: "medium" });
    expect(describeChange({ ...c, op: "more", before: 1.2, after: 1.4 })).toMatchObject({ before: "high", after: "high, stronger" });
  });
});

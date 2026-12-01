import { describe, expect, it } from "vitest";
import { trailsOff } from "./trailing";

describe("trailsOff", () => {
  it("catches fillers and dangling words", () => {
    for (const t of ["Um I'm curious on", "um", "tell me about the", "what about Nvidia and", "so uh", "I'm curious about how", "Compare it with"])
      expect(trailsOff(t), t).toBe(true);
  });
  it("lets finished thoughts end", () => {
    for (const t of ["", "tell me more about Ergo", "stop", "what did Nvidia announce", "sure", "go on", "Thanks.", "what is going on"])
      expect(trailsOff(t), t).toBe(false);
  });
});

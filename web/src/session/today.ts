import type { TodayBrief } from "../contracts/api";
import { api } from "../lib/api";
import { navigate } from "../lib/router";
import { Store, useStore } from "../lib/store";
import { getConversation } from "./instance";

/** Today's brief, shared by the drive screen, the menu and the brief page. Polls while the
 * chief-of-staff run is still producing it, and loads it into the conversation once ready. */
export const today = new Store<{ brief: TodayBrief | null; error: string | null }>({ brief: null, error: null });

let started = false;
let timer: ReturnType<typeof setTimeout> | undefined;

async function load(): Promise<void> {
  try {
    const b = await api.today();
    today.set({ brief: b, error: null });
    if (b.status === "ready" && b.manifest) loadIntoConversation();
    else if (b.status === "pending") timer = setTimeout(() => void load(), 4000);
    else if (b.status === "onboarding_required") navigate("onboarding");
  } catch (err) {
    today.patch({ error: String(err) });
  }
}

/** Hand the ready brief to the (possibly new) conversation if it has nothing loaded yet. */
export function loadIntoConversation(): void {
  const b = today.get().brief;
  const conv = getConversation();
  if (b?.status === "ready" && b.manifest && conv.state.get().phase === "idle") conv.load(b.script, b.manifest);
}

/** Start loading (once per page) and return the current state. */
export function useToday() {
  if (!started) {
    started = true;
    void load();
  }
  return useStore(today);
}

/** Reload after onboarding or sign-in changes. */
export function reloadToday(): void {
  clearTimeout(timer);
  started = true;
  void load();
}

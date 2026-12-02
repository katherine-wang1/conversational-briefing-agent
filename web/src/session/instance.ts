import { api, resolveWsUrl } from "../lib/api";
import { auth } from "../lib/auth";
import { settings } from "../lib/settings";
import { Store, useStore } from "../lib/store";
import { Conversation } from "./conversation";

/** One live conversation per page, kept alive across tab switches (audio keeps playing). */
let conv: Conversation | null = null;
let unsubscribe: (() => void) | null = null;
/** The current conversation, observable (it is replaced after a session ends and is rated). */
const holder = new Store<Conversation | null>(null);

export function getConversation(): Conversation {
  if (!conv) {
    conv = new Conversation({
      createSession: (briefId) => api.createSession(briefId),
      wsUrl: (u) => resolveWsUrl(u, auth.get().token),
      settings: () => settings.get(),
      // Its brief was rebuilt (or the session ended): a fresh conversation picks up the current brief.
      onSessionGone: (code) => {
        if (code !== 4404 && code !== 4410) return; // sign-in problems are handled by the auth flow
        void import("./today").then((t) => {
          resetConversation();
          t.reloadToday();
        });
      },
    });
    // Speed and live log apply immediately when changed in Settings.
    const c = conv;
    let prev = settings.get();
    unsubscribe = settings.subscribe(() => {
      const cur = settings.get();
      if (cur.playback_rate !== prev.playback_rate || cur.show_debug !== prev.show_debug) {
        c.applySettings();
      }
      prev = cur;
    });
    // Handle for the debug panel and the Playwright smoke test.
    (window as unknown as { __conv?: Conversation }).__conv = conv;
    const created = conv;
    queueMicrotask(() => holder.set(created));
  }
  return conv;
}

export function resetConversation(): Conversation {
  conv?.dispose();
  unsubscribe?.();
  unsubscribe = null;
  conv = null;
  const next = getConversation();
  holder.set(next);
  return next;
}

/** The live conversation, re-rendering when it is replaced. */
export function useConversation(): Conversation {
  return useStore(holder) ?? getConversation();
}

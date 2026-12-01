import type {
  FeedbackCreated,
  FeedbackItem,
  FeedbackRequest,
  HistoryItem,
  InterestChange,
  InterestProposal,
  Me,
  OnboardingRequest,
  OpenQuestion,
  RatingRequest,
  SessionCreated,
  Settings,
  TodayBrief,
} from "../contracts/api";
import type { Interest } from "../contracts/brief";
import { auth } from "./auth";
import { config } from "./config";
import {
  historyFromApi,
  interestsFromApi,
  mePatchToApi,
  questionFromApi,
  questionsFromApi,
  turnsFromApi,
  unwrapList,
} from "./normalize";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  const token = auth.get().token;
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(`${config.apiBase}${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new ApiError(res.status, text || res.statusText);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const api = {
  me: () => request<Me>("GET", "/api/me"),
  patchMe: (patch: Partial<Settings> & { research_consent?: boolean }) =>
    request<Me>("PATCH", "/api/me", mePatchToApi(patch)),
  onboarding: (body: OnboardingRequest) => request<Me>("POST", "/api/onboarding", body),
  /** 200 ready brief, 202 `{status: "pending" | "failed", brief_id: null | id}`, or 409 before onboarding. */
  today: async (): Promise<TodayBrief> => {
    try {
      return await request<TodayBrief>("GET", "/api/briefs/today");
    } catch (err) {
      if (err instanceof ApiError && err.status === 409)
        return { brief_id: null, status: "onboarding_required", script: null, manifest: null };
      throw err;
    }
  },
  createSession: (brief_id: string) => request<SessionCreated>("POST", "/api/sessions", { brief_id }),
  history: async (days = 14): Promise<HistoryItem[]> =>
    historyFromApi(await request<unknown>("GET", `/api/history?days=${days}`)),
  transcript: async (sessionId: string) =>
    turnsFromApi(await request<unknown>("GET", `/api/sessions/${encodeURIComponent(sessionId)}/transcript`)),
  interests: async (): Promise<Interest[]> => interestsFromApi(await request<unknown>("GET", "/api/memory/interests")),
  patchInterest: (id: string, patch: Partial<Pick<Interest, "label" | "weight" | "explicit_pin">>) =>
    request<Interest>("PATCH", `/api/memory/interests/${encodeURIComponent(id)}`, patch),
  deleteInterest: (id: string) =>
    request<void>("DELETE", `/api/memory/interests/${encodeURIComponent(id)}`),
  /** Turn "drop robotics, more on enterprise AI" into proposed changes. Nothing is saved. */
  proposeInterestChanges: async (text: string): Promise<InterestProposal> => {
    const raw = await request<Partial<InterestProposal> | null>("POST", "/api/memory/interests/propose", {
      text: text.trim(),
    });
    const out: InterestProposal = { changes: Array.isArray(raw?.changes) ? raw.changes : [], summary: raw?.summary ?? "" };
    if (raw?.error) out.error = raw.error;
    return out;
  },
  /** Apply (possibly trimmed) proposed changes, sent back exactly as propose returned them;
   * returns the updated interests (the response is `{interests, applied}`). */
  applyInterestChanges: async (changes: InterestChange[]): Promise<Interest[]> =>
    interestsFromApi(await request<unknown>("POST", "/api/memory/interests/apply", { changes })),
  questions: async (): Promise<OpenQuestion[]> => questionsFromApi(await request<unknown>("GET", "/api/questions")),
  dismissQuestion: async (id: string): Promise<OpenQuestion> =>
    questionFromApi(
      await request<Record<string, unknown>>("PATCH", `/api/questions/${encodeURIComponent(id)}`, {
        status: "dismissed",
      }),
    ),
  rate: (body: RatingRequest) => request<void>("POST", "/api/ratings", body),
  /** A 404 means the given brief or session no longer exists for the user (e.g. the brief was
   * rebuilt): retry once without them, so the server attaches the latest brief and nothing is lost. */
  postFeedback: async (req: FeedbackRequest): Promise<FeedbackCreated> => {
    const body = feedbackBody(req);
    try {
      return await request<FeedbackCreated>("POST", "/api/feedback", body);
    } catch (err) {
      if (!(err instanceof ApiError) || err.status !== 404 || (!body.brief_id && !body.session_id)) throw err;
      return request<FeedbackCreated>("POST", "/api/feedback", { ...body, brief_id: undefined, session_id: undefined });
    }
  },
  /** The user's feedback, newest first; only one brief's when `briefId` is given. */
  listFeedback: async (briefId?: string | null): Promise<FeedbackItem[]> =>
    unwrapList<FeedbackItem>(
      await request<unknown>("GET", `/api/feedback${briefId ? `?brief_id=${encodeURIComponent(briefId)}` : ""}`),
      "feedback",
    ),
};

/** POST /api/feedback body: text trimmed, optional ids left out when unknown (the server then
 * attaches the user's latest brief). */
export function feedbackBody(req: FeedbackRequest): FeedbackRequest {
  const body: FeedbackRequest = { text: req.text.trim(), source: req.source, moment: req.moment };
  if (req.brief_id) body.brief_id = req.brief_id;
  if (req.session_id) body.session_id = req.session_id;
  if (req.story_ref) body.story_ref = req.story_ref;
  return body;
}

/** Resolve the WebSocket URL from POST /api/sessions. Browsers can't set headers on a WebSocket,
 * so the bearer token goes in the `token` query parameter.
 *
 * Same-origin mode (no VITE_API_BASE): connect to the ws_url's path on this page's origin. The
 * backend builds an absolute ws_url from its own view of the host, which behind the Vite proxy or an
 * HTTPS tunnel is `ws://localhost:8000` — unreachable from a phone, and mixed content on https. */
export function resolveWsUrl(wsUrl: string, token: string | null, apiBase = config.apiBase): string {
  const absolute = /^wss?:\/\//.test(wsUrl);
  let url: URL;
  if (absolute && apiBase) url = new URL(wsUrl);
  else {
    const u = absolute ? new URL(wsUrl) : null;
    url = new URL(u ? u.pathname + u.search : wsUrl, apiBase || window.location.origin);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  }
  if (token) url.searchParams.set("token", token);
  return url.toString();
}

/** Resolve a manifest segment URL (relative URLs are served by the API host). */
export function resolveAudioUrl(url: string): string {
  if (/^(https?:|blob:|data:)/.test(url)) return url;
  return `${config.apiBase}${url}`;
}

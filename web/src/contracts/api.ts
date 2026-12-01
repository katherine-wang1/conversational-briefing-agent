// REST shapes for TDD §11. These are NOT in app/contracts/ yet; they follow the table columns in
// TDD §10.2. The mock server (web/mock) implements exactly these. If W-E's API differs, adapt here.

import type { AudioManifest, BriefScript, Interest, InterestKind } from "./brief";
import type { CitationSource } from "./session";

export interface Settings {
  brief_time: string; // "07:30"
  timezone: string; // IANA
  voice: string; // TTS voice id
  stt_mode: "browser" | "server";
  auto_resume: boolean;
  headphones_mode: boolean; // stage-2 barge-in
  playback_rate?: number; // 0.8-2.0, default 1.2 (TODO 1.21)
  show_debug?: boolean; // live log
  length_pref?: "short" | "medium" | "long";
  depth_pref?: "light" | "standard" | "deep";
}

export interface Me {
  user_id: string;
  email: string;
  display_name?: string | null;
  onboarded: boolean;
  research_consent: boolean;
  settings: Settings;
}

export interface OnboardingRequest {
  interests_text: string;
  length_pref: "short" | "medium" | "long";
  depth_pref: "light" | "standard" | "deep";
  brief_time: string;
  timezone: string;
  research_consent: boolean;
}

export interface TodayBrief {
  // null while the brief is still pending (202) or before onboarding (409 onboarding_required)
  brief_id: string | null;
  status: "pending" | "ready" | "failed" | "onboarding_required";
  script: BriefScript | null;
  manifest: AudioManifest | null;
  /** While pending (additive): the worker is still gathering today's first news, or writing the brief. */
  stage?: "gathering_news" | "writing";
  /** Additive: what else today's run found for the user beyond the spoken brief, best first. */
  more_stories?: MoreStory[];
}

/** A story from the user's stored set that the spoken brief didn't cover (GET /briefs/today). */
export interface MoreStory {
  story_ref: string;
  rank: number;
  headline: string;
  summary: string;
  beat: string | null;
  url: string | null;
  relevance: number | null;
}

export interface SessionCreated {
  session_id: string;
  ws_url: string; // absolute ws(s):// or a path like /ws/session/{id}
}

export interface HistoryTurn {
  role: "user" | "agent";
  text: string;
  citations?: string[];
  sources?: CitationSource[]; // citations resolved by the server (TODO 1.22)
}

export interface HistoryItem {
  brief_id: string;
  local_date: string;
  headlines: string[];
  session_id?: string | null;
  turns?: HistoryTurn[];
}

export interface OpenQuestion {
  id: string;
  question: string;
  status: "open" | "researching" | "answered" | "unanswerable" | "delivered" | "dismissed" | "expired";
  answer?: { text: string } | null;
  citations?: string[];
  created_at: string;
  answered_at?: string | null;
}

export interface RatingRequest {
  session_id: string;
  usefulness: number; // 1-5
  per_story: Record<string, number>; // story_ref -> relevance 1-5
  learned_new: boolean;
  length_fit: "too_short" | "about_right" | "too_long";
  followup_useful: number | null; // 1-5, null if no follow-ups
}

// Session feedback (docs/feedback/CONTRACT.md).
export type FeedbackSource = "button" | "voice" | "typed";
export type FeedbackMoment = "anytime" | "brief_end" | "session_end" | "in_conversation";
export type FeedbackTopic =
  | "brief_writing"
  | "story_choice"
  | "length"
  | "voice_answers"
  | "audio"
  | "speech_input"
  | "app";

/** POST /api/feedback. `text` is 1-4000 chars after trimming; the server fills `brief_id` with the
 * user's latest brief when it is omitted. */
export interface FeedbackRequest {
  text: string;
  brief_id?: string | null;
  session_id?: string | null;
  source: FeedbackSource;
  moment: FeedbackMoment;
  story_ref?: string | null;
}

/** 201 response of POST /api/feedback. */
export interface FeedbackCreated {
  id: string;
  topic: FeedbackTopic | null;
  created_at: string;
}

/** One row of GET /api/feedback (newest first). */
export interface FeedbackItem {
  id: string;
  text: string;
  source: FeedbackSource;
  moment: FeedbackMoment;
  topic: FeedbackTopic | null;
  brief_id: string | null;
  session_id: string | null;
  story_ref: string | null;
  created_at: string;
}

export const FEEDBACK_MAX_CHARS = 4000;

// ---- updating interests by talking (docs/feedback/INTERESTS_CONTRACT.md) -----------------------

export type InterestChangeOp = "add" | "remove" | "more" | "less" | "pin" | "unpin";

/** One proposed or applied change. `before`/`after` are weights, filled by the server for display. */
export interface InterestChange {
  op: InterestChangeOp;
  /** The existing interest (every op except add). */
  interest_id: string | null;
  /** The user's words for it. */
  label: string;
  kind: InterestKind;
  subtopic?: string | null;
  entity?: string | null;
  /** null for a new add. */
  before: number | null;
  /** null for remove. */
  after: number | null;
}

/** POST /api/memory/interests/propose response. Nothing is saved; `changes` is empty when the
 * request was unclear (`summary` then asks what to change) or the model failed (HTTP 200 with
 * `error` set and an apologetic `summary`). Changes go back to apply exactly as returned. */
export interface InterestProposal {
  changes: InterestChange[];
  summary: string;
  error?: "model_failed" | "model_unavailable" | (string & {}) | null;
}

/** POST /api/memory/interests/apply response. */
export interface InterestApplied {
  interests: Interest[];
  applied: InterestChange[];
}

export type { Interest };

#!/usr/bin/env node
// Mock backend for web development: the REST endpoints of TDD §11 that the app uses, the
// /ws/session/{id} protocol of TDD §12.5 (app/contracts/session.py), and fake TTS audio.
//
//   node mock/server.mjs              # port 8787
//   MOCK_PORT=9000 MOCK_AUDIO_SCALE=0.3 MOCK_ANSWER_DELAY_MS=200 node mock/server.mjs
//
// Debug: GET /__mock/log returns every WebSocket frame (client and server) per session.
import http from "node:http";
import { fileURLToPath } from "node:url";
import { WebSocketServer } from "ws";
import { durationFor, fakeMp3 } from "./fakeAudio.mjs";
import {
  answerFor,
  BRIEF_ID,
  briefScript,
  history,
  initialInterests,
  initialQuestions,
  moreStories,
  sourcesFor,
  transcript,
} from "./fixtures.mjs";

// Field lists mirrored from app/contracts/session.py (extra="forbid"): reject unknown fields so
// the client can't drift from the contract without the mock noticing.
const CLIENT_FIELDS = {
  hello: ["type", "session_id", "client"],
  playback: ["type", "segment_id", "offset_ms", "completed"],
  interrupt: ["type", "segment_id", "offset_ms"],
  utterance: ["type", "text", "stt", "end_of_speech_ts"],
  utterance_audio: ["type", "format", "data_b64", "end_of_speech_ts"],
  control: ["type", "action"],
  debug_subscribe: ["type", "enabled"],
};
const REQUIRED = {
  hello: ["session_id"],
  playback: ["segment_id", "offset_ms"],
  interrupt: [],
  utterance: ["text"],
  utterance_audio: ["format", "data_b64"],
  control: ["action"],
  debug_subscribe: [],
};
const CONTROL_ACTIONS = ["skip", "next", "resume", "end", "play"];

// Session feedback (docs/feedback/CONTRACT.md).
const FEEDBACK_SOURCES = ["button", "voice", "typed"];
const FEEDBACK_MOMENTS = ["anytime", "brief_end", "session_end", "in_conversation"];
const FEEDBACK_FIELDS = ["text", "brief_id", "session_id", "source", "moment", "story_ref"];
// Keyword rules, first match wins (the real backend's rules may differ; the mock only needs a plausible topic).
const FEEDBACK_TOPICS = [
  ["speech_input", /\b(heard|hear me|misheard|transcri|mic|didn't catch)/i],
  ["audio", /\b(audio|volume|voice sounded|loud|quiet|robotic|pronounc)/i],
  ["length", /\b(too long|too short|length|shorter|longer|minutes?)\b/i],
  ["voice_answers", /\b(answer|question|follow-?up)/i],
  ["story_choice", /\b(stor(y|ies)|topic|relevant|irrelevant|care about|interest)/i],
  ["brief_writing", /\b(transition|writing|wording|script|tone|phras|summary)/i],
  ["app", /\b(app|button|screen|menu|tap|crash|bug)\b/i],
];

/** Validate a POST /api/feedback body; returns an error string or null. */
export function validateFeedback(b) {
  if (!b || typeof b !== "object") return "body must be an object";
  const extra = Object.keys(b).filter((k) => !FEEDBACK_FIELDS.includes(k));
  if (extra.length) return `unknown fields ${extra.join(",")}`;
  const text = typeof b.text === "string" ? b.text.trim() : "";
  if (text.length < 1 || text.length > 4000) return "text must be 1-4000 characters after trimming";
  if (b.source !== undefined && !FEEDBACK_SOURCES.includes(b.source)) return `bad source ${b.source}`;
  if (b.moment !== undefined && !FEEDBACK_MOMENTS.includes(b.moment)) return `bad moment ${b.moment}`;
  for (const k of ["brief_id", "session_id", "story_ref"])
    if (b[k] !== undefined && b[k] !== null && typeof b[k] !== "string") return `${k} must be a string`;
  return null;
}

export function feedbackTopic(text) {
  return FEEDBACK_TOPICS.find(([, re]) => re.test(text))?.[0] ?? null;
}

// ---- updating interests by talking (docs/feedback/INTERESTS_CONTRACT.md) ---------------------
// The real backend asks a model; the mock parses simple phrases ("drop X", "more on X", "less X",
// "add X", "pin X", "unpin X", "keep me posted on X"), clause by clause.
const INTEREST_OPS = ["add", "remove", "more", "less", "pin", "unpin"];
const INTEREST_KINDS = ["topic", "entity", "keep_posted"];
const WEIGHT_STEP = 0.2;
const CLAUSE_RULES = [
  ["unpin", /^(?:unpin|stop pinning)\s+(.+)$/i],
  ["pin", /^(?:pin|always (?:include|cover))\s+(.+)$/i],
  ["remove", /^(?:drop|remove|delete|forget|stop covering|no more)\s+(.+)$/i],
  ["more", /^(?:more weight on|more|boost)(?:\s+(?:on|about|of))?\s+(.+)$/i],
  ["less", /^(?:less|fewer|tone down)(?:\s+(?:on|about|of))?\s+(.+)$/i],
  ["keep_posted", /^keep me posted (?:on|about)\s+(.+)$/i],
  ["add", /^(?:add|follow|cover|track|start covering|i'?m into|i care about)\s+(.+)$/i],
];
const round2 = (x) => Math.round(x * 100) / 100;

function findInterest(interests, words) {
  const w = words.toLowerCase();
  const exact = interests.find((i) => i.label.toLowerCase() === w);
  if (exact) return exact;
  const sub = interests.find((i) => i.label.toLowerCase().includes(w) || w.includes(i.label.toLowerCase()));
  if (sub) return sub;
  const tokens = w.split(/\W+/).filter((t) => t.length > 3);
  return interests.find((i) => tokens.some((t) => i.label.toLowerCase().split(/\W+/).includes(t))) ?? null;
}

function medianOnboardingWeight(interests) {
  const ws = interests.filter((i) => i.source === "onboarding").map((i) => i.weight).sort((a, b) => a - b);
  if (!ws.length) return 0.5;
  const mid = Math.floor(ws.length / 2);
  return ws.length % 2 ? ws[mid] : (ws[mid - 1] + ws[mid]) / 2;
}

/** POST /api/memory/interests/propose: text + current interests -> {changes, summary}. Saves nothing. */
export function proposeInterestChanges(text, interests) {
  const clauses = String(text ?? "")
    .split(/[,;.\n]|\band\b|\bbut\b|\balso\b/i)
    .map((c) => c.trim().replace(/^(?:please|and|also|then)\s+/i, "").replace(/\s+please$/i, "").trim())
    .filter(Boolean);
  const changes = [];
  const addWeight = round2(Math.max(0.5, medianOnboardingWeight(interests)));
  for (const clause of clauses) {
    const rule = CLAUSE_RULES.map(([op, re]) => [op, clause.match(re)]).find(([, m]) => m);
    if (!rule) continue;
    let [op, m] = rule;
    const words = m[1].replace(/^(?:the|a|an)\s+/i, "").trim();
    if (!words) continue;
    const kind = op === "keep_posted" ? "keep_posted" : "topic";
    if (op === "keep_posted") op = "add";
    const it = findInterest(interests, words);
    if (op === "add" || (op === "more" && !it)) {
      if (it && op === "add") {
        changes.push({ op: "more", interest_id: it.id, label: it.label, kind: it.kind, subtopic: it.subtopic ?? null, entity: it.entity ?? null, before: it.weight, after: round2(it.weight + WEIGHT_STEP) });
      } else changes.push({ op: "add", interest_id: null, label: m[1].trim(), kind, subtopic: "other", entity: null, before: null, after: addWeight });
      continue;
    }
    if (!it) continue;
    const base = { interest_id: it.id, label: it.label, kind: it.kind, subtopic: it.subtopic ?? null, entity: it.entity ?? null, before: it.weight };
    if (op === "remove") changes.push({ op, ...base, after: null });
    else if (op === "more") changes.push({ op, ...base, after: round2(it.weight + WEIGHT_STEP) });
    else if (op === "less") changes.push({ op, ...base, after: round2(Math.max(0, it.weight - WEIGHT_STEP)) });
    else changes.push({ op, ...base, after: it.weight });
  }
  if (!changes.length)
    return { changes, summary: "I'm not sure what to change. Try something like “drop batteries, more on agent memory”." };
  const say = { add: "add", remove: "drop", more: "give more weight to", less: "give less weight to", pin: "pin", unpin: "unpin" };
  const parts = changes.map((c) => `${say[c.op]} ${c.label}`);
  const list = parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts.at(-1)}` : parts[0];
  return { changes, summary: `I'll ${list}.` };
}

/** Validate a POST /api/memory/interests/apply body; returns an error string or null. */
export function validateInterestChanges(body) {
  if (!body || !Array.isArray(body.changes)) return "changes must be a list";
  for (const c of body.changes) {
    if (!c || typeof c !== "object") return "each change must be an object";
    if (!INTEREST_OPS.includes(c.op)) return `bad op ${c.op}`;
    if (typeof c.label !== "string" || !c.label.trim()) return "label is required";
    if (c.kind !== undefined && c.kind !== null && !INTEREST_KINDS.includes(c.kind)) return `bad kind ${c.kind}`;
    if (c.op !== "add" && !c.interest_id && !c.label) return `${c.op} needs interest_id`;
  }
  return null;
}

/** Apply changes as explicit changes; returns the new interest list. */
export function applyInterestChanges(interests, changes) {
  let out = interests.map((i) => ({ ...i }));
  const addWeight = Math.max(0.5, medianOnboardingWeight(interests));
  for (const c of changes) {
    if (c.op === "add") {
      out.push({
        id: `i_${Math.random().toString(36).slice(2, 10)}`,
        label: c.label.trim(),
        subtopic: c.subtopic ?? "other",
        entity: c.entity ?? null,
        kind: c.kind ?? "topic",
        weight: round2(Math.max(addWeight, c.after ?? 0)),
        confidence: 0.6,
        explicit_pin: false,
        source: "explicit",
        last_reinforced_at: new Date().toISOString(),
      });
      continue;
    }
    const it = out.find((i) => i.id === c.interest_id) ?? findInterest(out, c.label);
    if (!it) continue;
    if (c.op === "remove") out = out.filter((i) => i !== it);
    else if (c.op === "more") it.weight = round2(Math.min(2, it.weight + WEIGHT_STEP));
    else if (c.op === "less") it.weight = round2(Math.max(0, it.weight - WEIGHT_STEP));
    else it.explicit_pin = c.op === "pin";
    if (c.op !== "remove") it.source = it.source === "onboarding" ? it.source : "explicit";
  }
  return out;
}

export function validateClientMessage(m) {
  if (!m || typeof m !== "object") return "not an object";
  const fields = CLIENT_FIELDS[m.type];
  if (!fields) return `unknown type ${m.type}`;
  const extra = Object.keys(m).filter((k) => !fields.includes(k));
  if (extra.length) return `unknown fields ${extra.join(",")}`;
  const missing = REQUIRED[m.type].filter((k) => m[k] === undefined || m[k] === null);
  if (missing.length) return `missing ${missing.join(",")}`;
  if (m.type === "control" && !CONTROL_ACTIONS.includes(m.action)) return `bad action ${m.action}`;
  if (m.type === "playback" && !Number.isInteger(m.offset_ms)) return "offset_ms must be int";
  if (m.type === "interrupt" && m.offset_ms !== undefined && !Number.isInteger(m.offset_ms))
    return "offset_ms must be int";
  return null;
}

export function startMockServer({
  port = Number(process.env.MOCK_PORT ?? 8787),
  audioScale = Number(process.env.MOCK_AUDIO_SCALE ?? 1),
  answerDelayMs = Number(process.env.MOCK_ANSWER_DELAY_MS ?? 400),
  quiet = false,
  // One recording per story (covers + starts_ms), like real narrative briefs; default one per sentence.
  storyAudio = process.env.MOCK_STORY_AUDIO === "1",
} = {}) {
  const log = (...a) => quiet || console.log("[mock]", ...a);
  const script = briefScript();
  const perSentence = script.sentences.map((s) => ({
    sid: s.sid,
    url: `/audio/${BRIEF_ID}/${s.sid}.mp3`,
    duration_ms: durationFor(s.text, audioScale),
    story_ref: s.story_ref,
  }));
  const manifest = { brief_id: BRIEF_ID, segments: storyAudio ? byStory(perSentence) : perSentence };

  const db = {
    me: {
      user_id: "user-mock",
      email: "dev@example.com",
      display_name: "Dev",
      onboarded: process.env.MOCK_ONBOARDED !== "false",
      research_consent: false,
      settings: {
        brief_time: "07:30",
        timezone: "America/Los_Angeles",
        voice: "default",
        stt_mode: "browser",
        auto_resume: true,
        headphones_mode: false,
        playback_rate: 1.2,
        show_debug: false,
      },
    },
    interests: initialInterests(),
    interestChanges: [], // applied changes, oldest first (GET /__mock/interest-changes)
    questions: initialQuestions(),
    ratings: [],
    feedback: [], // oldest first
    sessions: new Map(), // id -> { frames: [] }
  };
  let sessionCounter = 0;

  const json = (res, code, body) => {
    res.writeHead(code, { "Content-Type": "application/json", "Access-Control-Allow-Origin": "*" });
    res.end(body === undefined ? "" : JSON.stringify(body));
  };
  const readBody = (req) =>
    new Promise((resolve) => {
      let d = "";
      req.on("data", (c) => (d += c));
      req.on("end", () => {
        try {
          resolve(d ? JSON.parse(d) : {});
        } catch {
          resolve({});
        }
      });
    });

  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url, "http://x");
    const p = url.pathname;
    const m = req.method;
    if (m === "OPTIONS") {
      res.writeHead(204, {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "Authorization, Content-Type",
        "Access-Control-Allow-Methods": "GET, POST, PATCH, DELETE",
      });
      return res.end();
    }
    if (p === "/healthz") return json(res, 200, { ok: true });

    // Fake brief audio.
    const audio = p.match(/^\/audio\/([^/]+)\/([^/]+)\.mp3$/);
    if (audio) {
      const seg = manifest.segments.find((s) => s.sid === audio[2]);
      if (!seg) return json(res, 404, { detail: "no such segment" });
      const buf = fakeMp3(`${audio[1]}/${seg.sid}`, seg.duration_ms, "brief");
      res.writeHead(200, { "Content-Type": "audio/mpeg", "Content-Length": buf.length, "Cache-Control": "no-cache" });
      return res.end(buf);
    }

    if (p === "/__mock/log") {
      const out = {};
      for (const [id, s] of db.sessions) out[id] = s.frames;
      return json(res, 200, out);
    }
    if (p === "/__mock/ratings") return json(res, 200, db.ratings);
    if (p === "/__mock/feedback") return json(res, 200, db.feedback);
    if (p === "/__mock/interest-changes") return json(res, 200, db.interestChanges);

    if (!p.startsWith("/api/")) return json(res, 404, { detail: "not found" });
    if (!req.headers.authorization?.startsWith("Bearer ")) return json(res, 401, { detail: "missing bearer token" });

    if (p === "/api/me" && m === "GET") return json(res, 200, db.me);
    if (p === "/api/me" && m === "PATCH") {
      // Real backend shape (MePatch): profile fields flat, client settings under `settings`.
      const body = await readBody(req);
      if ("research_consent" in body) db.me.research_consent = !!body.research_consent;
      for (const k of ["brief_time", "timezone"]) if (k in body) db.me.settings[k] = body[k];
      db.me.settings = { ...db.me.settings, ...(body.settings ?? {}) };
      return json(res, 200, db.me);
    }
    if (p === "/api/onboarding" && m === "POST") {
      const body = await readBody(req);
      db.me.onboarded = true;
      db.me.research_consent = !!body.research_consent;
      db.me.settings.brief_time = body.brief_time ?? db.me.settings.brief_time;
      db.me.settings.timezone = body.timezone ?? db.me.settings.timezone;
      for (const [i, label] of String(body.interests_text ?? "")
        .split(/[,;\n]/)
        .map((x) => x.trim())
        .filter(Boolean)
        .entries())
        db.interests.push({
          id: `onb-${Date.now()}-${i}`,
          label,
          subtopic: "other",
          kind: "topic",
          weight: 0.5,
          confidence: 0.3,
          explicit_pin: false,
          source: "onboarding",
        });
      return json(res, 202, { status: "seeding", next: "/api/briefs/today" });
    }
    if (p === "/api/briefs/today" && m === "GET") {
      if (!db.me.onboarded) return json(res, 409, { status: "onboarding_required", local_date: script.local_date });
      return json(res, 200, { brief_id: BRIEF_ID, status: "ready", script, manifest, more_stories: moreStories() });
    }
    if (p === "/api/sessions" && m === "POST") {
      const id = `sess-${++sessionCounter}`;
      db.sessions.set(id, { frames: [] });
      return json(res, 201, { session_id: id, ws_url: `ws://localhost:${port}/ws/session/${id}` });
    }
    if (p === "/api/history" && m === "GET") return json(res, 200, history());
    const tr = p.match(/^\/api\/sessions\/([^/]+)\/transcript$/);
    if (tr && m === "GET") {
      const t = transcript(decodeURIComponent(tr[1]));
      return t ? json(res, 200, t) : json(res, 404, { detail: "not_found" });
    }
    if (p === "/api/memory/interests" && m === "GET") return json(res, 200, { interests: db.interests });
    if (p === "/api/memory/interests/propose" && m === "POST") {
      const body = await readBody(req);
      const text = typeof body.text === "string" ? body.text.trim() : "";
      if (!text) return json(res, 422, { detail: "text is required" });
      // e2e / screenshots: "mock-fail" is the backend's model-failure answer (HTTP 200), "mock-500" a server error.
      if (/\bmock-fail\b/i.test(text))
        return json(res, 200, {
          changes: [],
          summary: "Sorry, I couldn't work out those changes just now. Try again in a moment.",
          error: "model_failed",
        });
      if (/\bmock-500\b/i.test(text)) return json(res, 500, { detail: "mock failure" });
      return json(res, 200, proposeInterestChanges(text, db.interests));
    }
    if (p === "/api/memory/interests/apply" && m === "POST") {
      const body = await readBody(req);
      const err = validateInterestChanges(body);
      if (err) return json(res, 422, { detail: err });
      db.interests = applyInterestChanges(db.interests, body.changes);
      db.interestChanges.push(...body.changes);
      return json(res, 200, { interests: db.interests, applied: body.changes });
    }
    const interest = p.match(/^\/api\/memory\/interests\/(.+)$/);
    if (interest) {
      const id = decodeURIComponent(interest[1]);
      const it = db.interests.find((x) => x.id === id);
      if (!it) return json(res, 404, { detail: "no such interest" });
      if (m === "DELETE") {
        db.interests = db.interests.filter((x) => x.id !== id);
        return json(res, 204);
      }
      if (m === "PATCH") {
        const body = await readBody(req);
        for (const k of ["label", "weight", "explicit_pin"]) if (k in body) it[k] = body[k];
        return json(res, 200, it);
      }
    }
    if (p === "/api/questions" && m === "GET") return json(res, 200, { questions: db.questions });
    const q = p.match(/^\/api\/questions\/(.+)$/);
    if (q && m === "PATCH") {
      const it = db.questions.find((x) => x.id === decodeURIComponent(q[1]));
      if (!it) return json(res, 404, { detail: "no such question" });
      Object.assign(it, await readBody(req));
      return json(res, 200, it);
    }
    if (p === "/api/ratings" && m === "POST") {
      const body = await readBody(req);
      db.ratings.push(body);
      return json(res, 201, { id: `ra-${db.ratings.length}`, ...body });
    }
    if (p === "/api/feedback" && m === "POST") {
      const body = await readBody(req);
      const err = validateFeedback(body);
      if (err) return json(res, 422, { detail: err });
      // Like the backend: ids that don't exist for the user are a 404 (the client retries without them).
      if (body.brief_id && body.brief_id !== BRIEF_ID) return json(res, 404, { detail: "brief_not_found" });
      if (body.session_id && !db.sessions.has(body.session_id)) return json(res, 404, { detail: "session_not_found" });
      const text = body.text.trim();
      const row = {
        id: `fb_${String(db.feedback.length + 1).padStart(4, "0")}`,
        text,
        source: body.source ?? "button",
        moment: body.moment ?? "anytime",
        topic: feedbackTopic(text),
        brief_id: body.brief_id ?? BRIEF_ID, // defaults to the user's latest brief
        session_id: body.session_id ?? null,
        story_ref: body.story_ref ?? null,
        created_at: new Date().toISOString(),
      };
      db.feedback.push(row);
      return json(res, 201, { id: row.id, topic: row.topic, created_at: row.created_at });
    }
    if (p === "/api/feedback" && m === "GET") {
      const briefId = url.searchParams.get("brief_id");
      const rows = db.feedback.filter((f) => !briefId || f.brief_id === briefId).reverse();
      return json(res, 200, { feedback: rows });
    }
    return json(res, 404, { detail: `no route ${m} ${p}` });
  });

  // ---- WebSocket session ----------------------------------------------------------------------

  const wss = new WebSocketServer({ noServer: true });
  server.on("upgrade", (req, socket, head) => {
    const match = new URL(req.url, "http://x").pathname.match(/^\/ws\/session\/([^/]+)$/);
    if (!match) return socket.destroy();
    wss.handleUpgrade(req, socket, head, (ws) => runSession(ws, decodeURIComponent(match[1])));
  });

  function runSession(ws, sessionId) {
    if (!db.sessions.has(sessionId)) db.sessions.set(sessionId, { frames: [] });
    const rec = db.sessions.get(sessionId);
    let state = "READY";
    let interrupted = null; // {segment_id, offset_ms}
    let answerGen = 0;
    let turn = 0;
    let seq = 0;
    let debug = false;

    const send = (msg) => {
      if (ws.readyState !== ws.OPEN) return;
      rec.frames.push({
        dir: "out",
        t: Date.now(),
        msg: msg.type === "tts_chunk" ? { ...msg, data_b64: "<mp3>" } : msg,
      });
      ws.send(JSON.stringify(msg));
    };
    // Live log: fake server-side debug events, only after debug_subscribe (like the real server).
    const dbg = (kind, text, data = {}) => {
      if (debug) send({ type: "debug", kind, text, ts: Date.now() / 1000, data });
    };
    const setState = (s) => {
      if (s === state) return;
      dbg("state", `${state} → ${s}`, { prev: state, state: s });
      state = s;
      send({ type: "state", state: s });
    };
    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

    async function answer(userText) {
      const gen = ++answerGen;
      const turnId = `t${++turn}`;
      send({ type: "transcript", role: "user", text: userText, turn_id: `${turnId}-u`, citations: [] });
      dbg("heard", `heard: ${userText}`, { turn_id: turnId });
      setState("THINKING");
      const a = answerFor(userText);
      await sleep(answerDelayMs);
      if (gen !== answerGen) return;
      dbg("model", `voice.turn round 1: mock-model · ${answerDelayMs} ms · 1200 in / 40 out · $0.0001`, {
        role: "voice.turn",
        model: "mock-model",
        latency_ms: answerDelayMs,
        tokens_in: 1200,
        tokens_out: 40,
        cost_usd: 0.0001,
      });
      setState("SPEAKING_ANSWER");
      let text = "";
      for (const [i, sentence] of a.sentences.entries()) {
        if (gen !== answerGen) return;
        text = text ? `${text} ${sentence}` : sentence;
        const sentenceId = `${turnId}-${i + 1}`;
        send({
          type: "transcript",
          role: "agent",
          text,
          turn_id: turnId,
          citations: a.citations,
          sources: sourcesFor(a.citations),
        });
        dbg("speak", `say #${i + 1}: ${sentence}`, { n: i + 1 });
        const mp3 = fakeMp3(sentenceId + userText, durationFor(sentence, audioScale), "answer");
        send({
          type: "tts_chunk",
          seq: seq++,
          format: "mp3",
          data_b64: mp3.toString("base64"),
          sentence_id: sentenceId,
        });
        await sleep(120);
      }
      if (gen !== answerGen) return;
      if (a.bookmark) send({ type: "bookmark_created", question_id: `q-${Date.now()}` });
      if (interrupted) {
        send({ type: "resume_brief", segment_id: interrupted.segment_id });
        interrupted = null;
      } else setState("OPEN_FLOOR");
    }

    ws.on("message", (raw) => {
      let m;
      try {
        m = JSON.parse(String(raw));
      } catch {
        return send({ type: "error", code: "bad_json", message: "frame is not JSON" });
      }
      rec.frames.push({
        dir: "in",
        t: Date.now(),
        msg: m.type === "utterance_audio" ? { ...m, data_b64: `<${m.data_b64?.length}b>` } : m,
      });
      const err = validateClientMessage(m);
      if (err) {
        log("bad client frame:", err, m);
        return send({ type: "error", code: "bad_message", message: err });
      }
      switch (m.type) {
        case "hello":
          send({ type: "state", state });
          break;
        case "debug_subscribe":
          debug = m.enabled !== false;
          dbg("info", `live log on · session ${sessionId} · state ${state}`);
          break;
        case "playback":
          if (!["LISTENING", "THINKING"].includes(state)) setState("PLAYING_BRIEF");
          break;
        case "interrupt":
          answerGen++; // cancel any answer in flight
          if (m.segment_id) interrupted = { segment_id: m.segment_id, offset_ms: m.offset_ms ?? 0 };
          setState("LISTENING");
          break;
        case "utterance":
          void answer(m.text);
          break;
        case "utterance_audio":
          // Fake server STT: we don't decode audio; reply as if it heard a fixed question.
          void answer("(server STT) who funded that?");
          break;
        case "control":
          if (m.action === "end") {
            answerGen++;
            setState("ENDED");
          } else if (m.action === "resume") {
            answerGen++;
            interrupted = null;
            setState("PLAYING_BRIEF");
          } else {
            answerGen++;
            interrupted = null;
            setState("PLAYING_BRIEF");
          }
          break;
      }
    });
  }

  return new Promise((resolve) => {
    server.listen(port, () => {
      log(`listening on http://localhost:${port} (audio scale ${audioScale})`);
      resolve({
        port,
        close: () =>
          new Promise((r) => {
            for (const c of wss.clients) c.terminate();
            server.close(() => r());
          }),
      });
    });
  });
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  void startMockServer();
}

/** Merge consecutive sentences of one story into one recording that covers the rest (real briefs do this). */
function byStory(segs) {
  const out = [];
  for (const g of segs) {
    const last = out[out.length - 1];
    if (last && g.story_ref && last.story_ref === g.story_ref) {
      last.covers.push(g.sid);
      last.starts_ms.push(last.duration_ms);
      last.duration_ms += g.duration_ms;
    } else out.push({ ...g, covers: [], starts_ms: [0] });
  }
  return out.map((g) => (g.covers.length ? g : { ...g, starts_ms: [] }));
}

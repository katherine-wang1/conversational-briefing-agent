// Live end-to-end run of session feedback against the real backend (results.md next to this folder).
// Needs `./scripts/dev.sh` running on :8000 and a global Playwright:
//   NODE_PATH=$(npm root -g) OUT=<dir> node live.mjs
// Steps 1-6 of results.md in one browser session (a reload in step 5). Writes <OUT>/live.json and
// screenshots to <OUT>/shots/. DB rows are read with psql (su postgres) after each send.
import fs from "node:fs";
import os from "node:os";
import { execSync } from "node:child_process";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { chromium } = require("playwright");

const OUT = process.env.OUT || `${os.tmpdir()}/feedback-live`;
const BASE = process.env.BASE || "http://localhost:8000";
const SHOTS = process.env.SHOTS || `${OUT}/shots`;
fs.mkdirSync(SHOTS, { recursive: true });
const AUTH = { Authorization: "Bearer dev" };

const STT_STUB = `
(() => {
  class FakeRecognition {
    constructor() { this.onresult = null; this.onerror = null; this.onend = null; this._t = null; }
    start() { window.__sttStarts = (window.__sttStarts || 0) + 1;
      this._t = setTimeout(() => this._emit(false, (window.__sttText||"").split(" ").slice(0,2).join(" ")), 300); }
    _emit(isFinal, text) { const res = [{ transcript: text }]; res.isFinal = isFinal;
      this.onresult && this.onresult({ resultIndex: 0, results: { length: 1, 0: res } }); }
    stop() { clearTimeout(this._t);
      setTimeout(() => { this._emit(true, window.__sttText || "what is that?"); this.onend && this.onend(); }, 50); }
    abort() { clearTimeout(this._t); setTimeout(() => this.onend && this.onend(), 0); }
  }
  window.webkitSpeechRecognition = FakeRecognition; window.SpeechRecognition = FakeRecognition;
})();`;

const out = { checks: [], rows: {}, log: [] };
const check = (step, name, ok, detail = "") => {
  out.checks.push({ step, name, ok: !!ok, detail: typeof detail === "string" ? detail : JSON.stringify(detail) });
  console.log(ok ? "  ok  " : "  FAIL", `[${step}]`, name, detail ? `(${(typeof detail === "string" ? detail : JSON.stringify(detail)).slice(0, 300)})` : "");
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const sql = (q) =>
  JSON.parse(
    execSync(`su postgres -c "psql -d briefing -At -c \\"select coalesce(json_agg(t), '[]') from (${q.replace(/"/g, '\\\\\\"')}) t\\""`, {
      encoding: "utf8",
    }).trim() || "[]",
  );
const lastFeedback = () =>
  sql("select id, source, moment, topic, brief_id, session_id, story_ref, text, status from session_feedback order by created_at desc limit 1")[0];
const feedbackCount = () => sql("select count(*) as n from session_feedback")[0].n;

const ctx = await chromium.launchPersistentContext(`${OUT}/profile`, {
  headless: true,
  timezoneId: "America/Los_Angeles",
  viewport: { width: 390, height: 844 },
  deviceScaleFactor: 1,
  serviceWorkers: "block",
  permissions: ["microphone"],
  args: ["--autoplay-policy=no-user-gesture-required", "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"],
});
await ctx.addInitScript(STT_STUB);
const page = ctx.pages()[0] || (await ctx.newPage());
page.on("pageerror", (e) => { out.log.push("[pageerror] " + e.message); console.log("[pageerror]", e.message); });
page.on("console", (m) => { if (m.type() === "error") { out.log.push(`[console.error] ${m.text()}`); console.log("[console.error]", m.text().slice(0, 300)); } });
page.on("response", (r) => { const u = r.url(); if (/\/api\/feedback/.test(u)) out.log.push(`[http ${r.status()}] ${r.request().method()} ${u}`); });

const conv = (e) => page.evaluate(`(() => { const c = window.__conv; return ${e}; })()`);
const phase = () => conv("c ? c.state.get().phase : null").catch(() => null);
const waitPhase = async (want, ms) => {
  const ws = Array.isArray(want) ? want : [want];
  const t = Date.now();
  while (Date.now() - t < ms) { const p = await phase(); if (ws.includes(p)) return p; await sleep(250); }
  return await phase();
};
const outFrames = () => conv("c.frames.filter(f => f.dir === 'out' && f.msg.type !== 'playback').map(f => f.msg)");
const inFrames = () => conv("c.frames.filter(f => f.dir === 'in').map(f => f.msg)");
const goto = (r) => page.evaluate((x) => (window.location.hash = `/${x}`), r);
const shot = (n) => page.screenshot({ path: `${SHOTS}/${n}.png` });
async function waitSent() {
  await page.waitForSelector('[data-testid="feedback-sent"], [data-testid="feedback-sheet"] [role="alert"]', { timeout: 15000 });
  const err = page.locator('[data-testid="feedback-sheet"] [role="alert"]');
  if (await err.count()) throw new Error(`feedback send failed: ${await err.textContent()}`);
}
async function ensureReady() {
  if (await page.getByTestId("dev-login").isVisible().catch(() => false)) await page.getByTestId("dev-login").click();
  const t = Date.now();
  while (Date.now() - t < 15 * 60_000) {
    if ((await phase()) === "ready") return true;
    if (await page.getByTestId("dev-login").isVisible().catch(() => false)) await page.getByTestId("dev-login").click();
    await sleep(3000);
  }
  return false;
}
async function play(minSeg = 1) {
  await page.getByTestId("talk").click();
  await waitPhase("playing", 15000);
  await page.waitForFunction(
    (n) => window.__conv.state.get().segmentIndex >= n && window.__conv.out.el.currentTime > 0.3,
    minSeg,
    { timeout: 60000 },
  );
}

try {
  // ---- 1. sign in, today's brief, play ----
  const t0 = Date.now();
  await page.goto(`${BASE}/?stt=browser&vad=energy#/today`);
  await shot("01-signin-or-preparing");
  const ready = await ensureReady();
  check(1, "today's brief ready on the drive screen", ready, `${Math.round((Date.now() - t0) / 1000)} s`);
  const today = await (await fetch(`${BASE}/api/briefs/today`, { headers: AUTH })).json();
  out.briefId = today.brief_id;
  check(1, "GET /api/briefs/today: ready with a manifest", today.status === "ready" && !!today.manifest, `${today.brief_id} ${today.local_date} ${today.status}`);
  await play(1);
  out.sessionId = await conv("c.state.get().sessionId");
  check(1, "playback started (phase playing, audio advancing, session open)", (await phase()) === "playing" && !!out.sessionId, out.sessionId);
  await shot("02-playing");

  // ---- 2. drive-screen feedback button ----
  const before = (await outFrames()).length;
  const storyRef = await conv("c.state.get().storyRef");
  await page.getByTestId("feedback-btn").click();
  await page.getByTestId("feedback-sheet").waitFor();
  const held = await conv("({phase: c.state.get().phase, held: c.state.get().held, paused: c.out.el.paused})");
  check(2, "sheet opens; brief held locally (phase paused, audio paused)", held.phase === "paused" && held.held && held.paused, held);
  check(2, "sheet moment is anytime", (await page.getByTestId("feedback-sheet").getAttribute("data-moment")) === "anytime");
  await page.getByTestId("feedback-text").fill("The transitions between stories felt forced tonight");
  await shot("03-drive-sheet-typed");
  await page.getByTestId("feedback-send").click();
  await waitSent();
  check(2, "Send shows 'Got it, thanks.'", (await page.getByTestId("feedback-sent").textContent()) === "Got it, thanks.");
  await shot("04-drive-sheet-sent");
  await page.waitForSelector('[data-testid="feedback-sheet"]', { state: "detached" });
  const after = await outFrames();
  check(2, "nothing sent on the WebSocket while the sheet was open", after.length === before, after.slice(before));
  let row = lastFeedback();
  out.rows.drive = row;
  check(2, "session_feedback row: typed / anytime / brief + session / topic brief_writing / story_ref",
    row && row.source === "typed" && row.moment === "anytime" && row.brief_id === out.briefId && row.session_id === out.sessionId && row.topic === "brief_writing" && row.story_ref === storyRef,
    row);
  await sleep(800);
  check(2, "brief stays paused after the sheet closes", (await phase()) === "paused");
  await page.getByRole("button", { name: "Resume the brief" }).click();
  check(2, "Resume the brief plays again", (await waitPhase("playing", 8000)) === "playing");
  await sleep(2500);

  // ---- 3. menu -> Feedback with (stubbed) speech-to-text ----
  await goto("menu");
  await page.getByTestId("menu-feedback").click();
  await page.getByTestId("feedback-sheet").waitFor();
  const spoken = "the answers to my questions were a bit long";
  await page.evaluate((t) => (window.__sttText = t), spoken);
  await page.getByTestId("feedback-mic").click();
  await page.waitForFunction(() => document.querySelector('[data-testid="feedback-text"]')?.value === "the answers", null, { timeout: 5000 });
  check(3, "live transcript shows in the text field while listening", true);
  await shot("05-menu-sheet-listening");
  await page.getByTestId("feedback-mic").click();
  await page.waitForFunction((t) => document.querySelector('[data-testid="feedback-text"]')?.value === t, spoken, { timeout: 5000 });
  await page.getByTestId("feedback-send").click();
  await waitSent();
  await page.waitForSelector('[data-testid="feedback-sheet"]', { state: "detached" });
  row = lastFeedback();
  out.rows.menu = row;
  check(3, "row: source button / moment anytime / text as spoken / topic voice_answers",
    row && row.source === "button" && row.moment === "anytime" && row.text === spoken && row.topic === "voice_answers" && row.session_id === out.sessionId, row);
  await goto("today");
  await page.getByTestId("talk").waitFor();
  const p3 = await phase();
  if (p3 === "paused") await page.getByRole("button", { name: "Resume the brief" }).click();
  check(3, "back on the drive screen, brief resumes", (await waitPhase("playing", 8000)) === "playing", p3);
  await sleep(2000);

  // ---- 4. voice tool: feedback said to the agent, then a news question ----
  const nBefore4 = feedbackCount();
  const seenIn = (await inFrames()).length;
  await goto("brief");
  await page.locator("#ask-input").fill("That transition felt forced, and the voice is a bit fast.");
  await page.getByRole("button", { name: "Ask" }).click();
  const p4 = await waitPhase(["answering"], 45000);
  await page.waitForFunction(() => window.__conv.state.get().transcript.some((l) => l.role === "agent" && !l.pending), null, { timeout: 45000 }).catch(() => {});
  await sleep(1500);
  await shot("06-voice-feedback-ack");
  const ack = await conv("c.state.get().transcript.filter(l => l.role === 'agent').map(l => l.text)");
  out.voiceAck = ack;
  const after4 = await waitPhase(["playing", "open_floor"], 45000); // auto-resume passes through "paused"
  const vrows = sql(`select id, source, moment, topic, brief_id, session_id, story_ref, text from session_feedback order by created_at desc limit ${Math.max(1, feedbackCount() - nBefore4)}`);
  out.rows.voice = vrows;
  const v = vrows.find((r) => r.source === "voice");
  check(4, "agent answered (phase answering)", p4 === "answering", p4);
  check(4, "acknowledgement is short (<= 25 words)", ack.length && ack.at(-1).split(/\s+/).length <= 25, ack.at(-1));
  check(4, "row: source voice / moment in_conversation / session + brief set", v && v.moment === "in_conversation" && v.session_id === out.sessionId && v.brief_id === out.briefId, vrows);
  check(4, "brief goes on afterwards", after4 === "playing", after4);
  const tools4 = sql(`select role, seq, text, action from turns where session_id = '${out.sessionId}' order by seq desc limit 4`);
  out.turnsAfterVoiceFeedback = tools4;
  out.signals = sql(`select type, payload, interest_hint, explicit, created_at from memory_signals where session_id = '${out.sessionId}' order by created_at`);

  // a normal news question (spoken, stubbed STT) must not become feedback
  await goto("today");
  await page.getByTestId("talk").waitFor();
  if ((await phase()) !== "playing") { const sx = await phase(); if (sx === "paused") await page.getByRole("button", { name: "Resume the brief" }).click(); await waitPhase("playing", 8000); }
  await sleep(1500);
  const nBeforeQ = feedbackCount();
  await page.evaluate(() => (window.__sttText = "Who is behind that, and why does it matter now?"));
  await page.getByTestId("talk").click();
  const pl = await waitPhase("listening", 5000);
  await sleep(1200);
  await page.getByTestId("talk").click();
  const pa = await waitPhase("answering", 45000);
  await sleep(2000);
  await shot("07-news-question-answering");
  const back = await waitPhase(["playing", "open_floor"], 90000);
  const answer = await conv("c.state.get().transcript.filter(l => l.role === 'agent').map(l => l.text).at(-1)");
  out.newsAnswer = answer;
  check(4, "news question: listening -> answered -> brief resumes", pl === "listening" && pa === "answering" && ["playing", "open_floor"].includes(back), `${pl} ${pa} ${back}`);
  check(4, "news question NOT stored as feedback", feedbackCount() === nBeforeQ, `${nBeforeQ} -> ${feedbackCount()}`);

  // ---- 5. brief end cue ----
  await conv("c.jumpTo(c.player.segments.length - 1)");
  const pe = await waitPhase("open_floor", 120000);
  check(5, "skipped to the last segment; brief finished (open_floor)", pe === "open_floor", pe);
  await page.getByTestId("feedback-cue").waitFor({ timeout: 5000 }).catch(() => {});
  const cueN = await page.getByTestId("feedback-cue").count();
  check(5, "brief-end cue shows once", cueN === 1, cueN);
  await shot("08-brief-end-cue");
  await page.getByTestId("feedback-cue").getByRole("button", { name: "How was today's brief?" }).click();
  check(5, "cue opens the sheet with moment brief_end", (await page.getByTestId("feedback-sheet").getAttribute("data-moment")) === "brief_end");
  await page.getByTestId("feedback-text").fill("Good mix of stories today, but it was a bit too long");
  await page.getByTestId("feedback-send").click();
  await waitSent();
  await page.waitForSelector('[data-testid="feedback-sheet"]', { state: "detached" });
  row = lastFeedback();
  out.rows.briefEnd = row;
  check(5, "row: typed / brief_end / topic length", row && row.moment === "brief_end" && row.source === "typed" && row.brief_id === out.briefId && row.topic === "length", row);
  check(5, "cue gone after use", (await page.getByTestId("feedback-cue").count()) === 0);
  // Reload: a new session, play to the end again; the cue must not come back for this brief.
  await page.reload();
  await ensureReady();
  await play(0);
  out.sessionId2 = await conv("c.state.get().sessionId");
  await conv("c.jumpTo(c.player.segments.length - 1)");
  const pe2 = await waitPhase("open_floor", 120000);
  await sleep(1500);
  check(5, "after reload, at the end again: no cue for this brief", pe2 === "open_floor" && (await page.getByTestId("feedback-cue").count()) === 0, pe2);
  await shot("09-after-reload-no-cue");

  // ---- 6. End -> rating sheet -> say it in your own words ----
  await goto("brief");
  await page.getByTestId("end").click();
  await page.getByTestId("rating-sheet").waitFor();
  await shot("10-rating-sheet");
  await page.getByTestId("rating-feedback").click();
  await page.getByTestId("feedback-sheet").waitFor();
  check(6, "rating sheet entry opens the sheet with moment session_end", (await page.getByTestId("feedback-sheet").getAttribute("data-moment")) === "session_end");
  await page.getByTestId("feedback-text").fill("Overall a useful session, I liked being able to ask follow-ups");
  await shot("11-session-end-sheet");
  await page.getByTestId("feedback-send").click();
  await waitSent();
  await page.waitForSelector('[data-testid="feedback-sheet"]', { state: "detached" });
  row = lastFeedback();
  out.rows.sessionEnd = row;
  check(6, "row: typed / session_end / session 2", row && row.moment === "session_end" && row.session_id === out.sessionId2 && row.brief_id === out.briefId, row);
  check(6, "rating sheet still there afterwards", await page.getByTestId("rating-sheet").isVisible());
  await shot("12-rating-after-feedback");

  // ---- 7. GET /api/feedback ----
  const list = (await (await fetch(`${BASE}/api/feedback`, { headers: AUTH })).json()).feedback;
  out.apiList = list;
  const times = list.map((f) => Date.parse(f.created_at));
  check(7, "GET /api/feedback: all items, newest first", list.length === feedbackCount() && times.every((t, i) => i === 0 || times[i - 1] >= t), `${list.length} items: ${list.map((f) => `${f.source}/${f.moment}`).join(", ")}`);
  const listB = (await (await fetch(`${BASE}/api/feedback?brief_id=${out.briefId}`, { headers: AUTH })).json()).feedback;
  check(7, "GET /api/feedback?brief_id=: only this brief", listB.length && listB.every((f) => f.brief_id === out.briefId), listB.length);
} catch (e) {
  check("x", "driver error", false, String(e && e.stack || e));
  await shot("zz-error").catch(() => {});
} finally {
  fs.writeFileSync(`${OUT}/live.json`, JSON.stringify(out, null, 1));
  await ctx.close();
  const fails = out.checks.filter((c) => !c.ok).length;
  console.log(`\n${out.checks.length - fails}/${out.checks.length} checks passed`);
}

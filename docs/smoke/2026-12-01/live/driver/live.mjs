// Live end-to-end run of the stop control, Kate's 2026-12-01 voice pain points, interests by voice
// and the Memory page "Tell me what to change", against the real backend (results.md next to this
// folder). Reuses the 2026-11-30 feedback-live driver's setup. Needs `./scripts/dev.sh` on :8000 and a
// global Playwright:
//   NODE_PATH=$(npm root -g) OUT=<dir> STEPS=1,2,3,4,5 node live.mjs
// Step 2 questions come from env (they depend on today's brief): Q_COMPARE, Q_REPHRASE.
// Step 3 interests: DROP, LESS (labels of existing interests).
// Writes <OUT>/live-<steps>.json and screenshots to <OUT>/shots/.
import fs from "node:fs";
import os from "node:os";
import { execSync } from "node:child_process";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { chromium } = require("playwright");

const OUT = process.env.OUT || `${os.tmpdir()}/live2`;
const BASE = process.env.BASE || "http://localhost:8000";
const SHOTS = process.env.SHOTS || `${OUT}/shots`;
const STEPS = new Set((process.env.STEPS || "1,2,3,4,5").split(",").map((x) => x.trim()));
fs.mkdirSync(SHOTS, { recursive: true });
const AUTH = { Authorization: "Bearer dev" };
const UID = "00000000-0000-4000-8000-000000000001";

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

const out = { checks: [], answers: [], rows: {}, log: [] };
const check = (step, name, ok, detail = "") => {
  const d = typeof detail === "string" ? detail : JSON.stringify(detail);
  out.checks.push({ step, name, ok: !!ok, detail: d });
  console.log(ok ? "  ok  " : "  FAIL", `[${step}]`, name, d ? `(${d.slice(0, 400)})` : "");
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const sql = (q) =>
  JSON.parse(
    execSync(`su postgres -c "psql -d briefing -At -c \\"select coalesce(json_agg(t), '[]') from (${q.replace(/"/g, '\\\\\\"')}) t\\""`, {
      encoding: "utf8",
    }).trim() || "[]",
  );
const interests = () =>
  sql(`select id, label, kind, round(weight::numeric, 4) as weight, explicit_pin, source from interests where user_id = '${UID}' and run_id = 'live' order by weight desc`);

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

const conv = (e) => page.evaluate(`(() => { const c = window.__conv; return ${e}; })()`);
const phase = () => conv("c ? c.state.get().phase : null").catch(() => null);
const waitPhase = async (want, ms) => {
  const ws = Array.isArray(want) ? want : [want];
  const t = Date.now();
  while (Date.now() - t < ms) { const p = await phase(); if (ws.includes(p)) return p; await sleep(150); }
  return await phase();
};
const outFrames = () => conv("c.frames.filter(f => f.dir === 'out' && f.msg.type !== 'playback').map(f => f.msg)");
const inFrames = () => conv("c.frames.filter(f => f.dir === 'in').map(f => f.msg)");
const goto = (r) => page.evaluate((x) => (window.location.hash = `/${x}`), r);
const shot = (n) => page.screenshot({ path: `${SHOTS}/${n}.png` });
const audio = () => conv("({paused: c.out.el.paused, owner: c.out.owner, t: c.out.el.currentTime, src: (c.out.el.src||'').slice(-60)})");
const st = () => conv("(() => { const s = c.state.get(); return {phase: s.phase, seg: s.segmentIndex, pendingResume: s.pendingResume, held: s.held, interruptedAt: s.interruptedAt}; })()");
const segId = () => conv("c.player && c.player.segments[c.state.get().segmentIndex] ? c.player.segments[c.state.get().segmentIndex].segment_id || c.player.segments[c.state.get().segmentIndex].id : null");

async function ensureReady() {
  const t = Date.now();
  while (Date.now() - t < 15 * 60_000) {
    if (await page.getByTestId("dev-login").isVisible().catch(() => false)) await page.getByTestId("dev-login").click();
    const p = await phase();
    if (p && p !== "idle" && p !== "loading" && p !== null) return p;
    await sleep(3000);
  }
  return await phase();
}
async function play(minSeg = 1) {
  await page.getByTestId("talk").click();
  await waitPhase("playing", 15000);
  await page.waitForFunction(
    (n) => window.__conv.state.get().segmentIndex >= n && window.__conv.out.el.currentTime > 0.3,
    minSeg,
    { timeout: 90000 },
  );
}
async function ensurePlaying() {
  const p = await phase();
  if (p === "playing") return;
  if (p === "paused") {
    const btn = page.getByTestId("stop-control");
    if ((await btn.count()) && (await btn.getAttribute("data-action")) === "resume") await btn.click();
  }
  await waitPhase("playing", 10000);
}
// Speak with the stubbed STT on the drive screen.
async function speak(text) {
  await page.evaluate((t) => (window.__sttText = t), text);
  await page.getByTestId("talk").click();
  const pl = await waitPhase("listening", 6000);
  await sleep(900);
  await page.getByTestId("talk").click();
  return pl;
}
const agentLines = () => conv("c.state.get().transcript.filter(l => l.role === 'agent' && !l.pending).map(l => l.text)");
// Ask (typed on the brief page), wait for the whole answer; returns {answer, tools, phases}.
async function ask(text, label) {
  const nA = (await agentLines()).length;
  const nIn = (await inFrames()).length;
  await goto("brief");
  await page.locator("#ask-input").waitFor();
  await page.locator("#ask-input").fill(text);
  await page.getByRole("button", { name: "Ask" }).click();
  const t0 = Date.now();
  // The server's turn is done when it sends the "turn done" (or "turn failed") live-log event; the
  // answer is done when its audio has finished too (phase leaves thinking/answering). The filler
  // ("Let me check.") can finish playing while a search is still running, so phase alone isn't enough.
  const turnDone = async () => (await inFrames()).slice(nIn).some((m) => m.type === "debug" && /^(turn done|turn failed)/.test(m.text));
  { const t = Date.now(); while (Date.now() - t < 120000 && !(await turnDone())) await sleep(300); }
  const end = await (async () => { const t = Date.now(); while (Date.now() - t < 120000) { const p = await phase(); if (!["thinking", "answering"].includes(p)) return p; await sleep(300); } return phase(); })();
  await sleep(500);
  const lines = (await agentLines()).slice(nA);
  const frames = (await inFrames()).slice(nIn);
  const debug = frames.filter((m) => m.type === "debug").map((m) => `${m.kind}: ${m.text}`);
  const tools = debug.filter((d) => /^tool: /.test(d));
  const rec = { label, q: text, answer: lines.join(" "), tools, end, turn: (await inFrames()).slice(nIn).filter((m) => m.type === "debug" && /^turn /.test(m.text)).map((m) => m.text), ms: Date.now() - t0, debug: debug.filter((d) => /^(tool|model|error|memory|drop|heard)/.test(d)) };
  out.answers.push(rec);
  console.log(`\n  Q: ${text}\n  A: ${rec.answer}\n  tools: ${JSON.stringify(tools)}\n`);
  return rec;
}
const OFFER = /(want me to|shall i|should i|would you like me to|i can (run|do|look|search|check|dig)|if you'd like)/i;
const firstSentence = (s) => (s.match(/^.*?[.!?](\s|$)/) || [s])[0].trim();

try {
  await page.goto(`${BASE}/?stt=browser&vad=energy#/today`);
  const p0 = await ensureReady();
  const today = await (await fetch(`${BASE}/api/briefs/today`, { headers: AUTH })).json();
  out.briefId = today.brief_id;
  out.stories = (today.manifest?.stories || today.script?.stories || []).map((s) => s.headline || s.title || s.story_ref);
  check(0, "today's brief ready", today.status === "ready", `${today.brief_id} ${today.local_date} ${p0}`);
  await conv("c.setDebug(true)");

  if (STEPS.has("1")) {
    // ---- 1a. Stop pill pauses at once, Resume continues from the sentence ----
    await play(1);
    out.sessionId = await conv("c.state.get().sessionId");
    await sleep(2500);
    const before = { ...(await st()), seg_id: await segId(), audio: await audio() };
    await shot("01-playing-pause-pill");
    const pill = page.getByTestId("stop-control");
    check(1, "drive pill offers Pause while playing", (await pill.getAttribute("data-action")) === "pause");
    const tClick = Date.now();
    await pill.click();
    const p1 = await waitPhase("paused", 2000);
    const tPaused = Date.now() - tClick;
    const a1 = await audio();
    await sleep(1500);
    const a1b = await audio();
    check(1, "Pause stops the brief at once (phase paused, audio paused, no drift)", p1 === "paused" && a1.paused && Math.abs(a1b.t - a1.t) < 0.05, { ms: tPaused, a1, a1b });
    const held = await st();
    check(1, "paused at the sentence that was playing", held.pendingResume === before.seg_id || held.seg === before.seg, { before, held });
    await shot("02-paused-resume-pill");
    check(1, "pill now offers Resume", (await pill.getAttribute("data-action")) === "resume");
    await pill.click();
    const p2 = await waitPhase("playing", 8000);
    await sleep(800);
    const resumed = { ...(await st()), seg_id: await segId(), audio: await audio() };
    check(1, "Resume plays again from that sentence", p2 === "playing" && (resumed.seg_id === held.pendingResume || resumed.seg === held.seg) && !resumed.audio.paused, resumed);

    // ---- 1b. Stop during an answer cuts the answer audio ----
    await sleep(1500);
    await speak("What is the first story about, in one sentence?");
    const pa = await waitPhase("answering", 60000);
    await page.waitForFunction(() => window.__conv.out.owner === "answer" && !window.__conv.out.el.paused && window.__conv.out.el.currentTime > 0.3, null, { timeout: 30000 }).catch(() => {});
    const aa = await audio();
    await shot("03-answering-stop-pill");
    const stopAct = await pill.getAttribute("data-action").catch(() => null);
    await pill.click();
    const p3 = await waitPhase(["paused", "open_floor"], 2000);
    const a3 = await audio();
    await sleep(3000);
    const a3b = await audio();
    const p3b = await phase();
    check(1, "during an answer the pill is Stop and cuts the answer audio", pa === "answering" && aa.owner === "answer" && stopAct === "stop" && p3 === "paused" && a3.paused && a3b.paused && p3b === "paused", { pa, aa, stopAct, p3, a3, a3b, p3b });
    await shot("04-answer-stopped");
    await pill.click(); // resume
    await waitPhase("playing", 8000);
    await sleep(2000);

    // ---- 1c. Menu / Memory pause; back offers Resume, no auto-play ----
    for (const route of ["menu", "memory"]) {
      await ensurePlaying();
      await sleep(1200);
      await goto(route);
      const pr = await waitPhase("paused", 2000);
      const ar = await audio();
      await sleep(1000);
      await shot(`05-${route}-paused`);
      check(1, `opening ${route} pauses (phase paused, audio paused)`, pr === "paused" && ar.paused, { pr, ar });
      await goto("today");
      await page.getByTestId("talk").waitFor();
      await sleep(3000);
      const back = await phase();
      const act = await page.getByTestId("stop-control").getAttribute("data-action").catch(() => null);
      check(1, `back from ${route}: still paused, pill offers Resume (no auto-play)`, back === "paused" && act === "resume" && (await audio()).paused, { back, act });
      if (route === "menu") await shot("06-back-from-menu-resume");
      await page.getByTestId("stop-control").click();
      check(1, `Resume after ${route} plays`, (await waitPhase("playing", 8000)) === "playing");
      await sleep(1500);
    }

    // ---- 1d. Saying just "stop" is local; a question with "stop" is sent ----
    await ensurePlaying();
    await sleep(1000);
    const nOut = (await outFrames()).length;
    await speak("stop");
    const ps = await waitPhase(["paused", "answering"], 6000);
    await sleep(2500);
    const sent = (await outFrames()).slice(nOut);
    const textSent = sent.filter((m) => m.type === "utterance" || m.type === "utterance_audio");
    check(1, 'saying "stop" pauses locally; no question sent', ps === "paused" && (await phase()) === "paused" && textSent.length === 0, { ps, sent: sent.map((m) => m.type) });
    await shot("07-voice-stop");
    await page.getByTestId("stop-control").click();
    await waitPhase("playing", 8000);
    await sleep(1500);
    const nOut2 = (await outFrames()).length;
    await speak("why did they stop the launch?");
    const pq = await waitPhase(["answering", "paused"], 60000);
    const sent2 = (await outFrames()).slice(nOut2).filter((m) => m.type === "utterance");
    check(1, '"why did they stop the launch?" is sent as a question', sent2.some((m) => /stop the launch/.test(m.text)) && pq === "answering", { pq, sent2 });
    await waitPhase(["playing", "paused", "open_floor"], 90000);
    const ql = (await agentLines()).at(-1);
    out.answers.push({ label: "1d stop-the-launch", q: "why did they stop the launch?", answer: ql });
  }

  if (STEPS.has("2")) {
    if (!(await conv("c.state.get().sessionId"))) await play(1);
    out.sessionId = await conv("c.state.get().sessionId");
    const q1 = process.env.Q_COMPARE;
    const q2 = process.env.Q_REPHRASE;
    const r1 = await ask(q1, "2a compare");
    await shot("10-compare-answer");
    check(2, "comparison: first sentence answers the exact question (review)", !!r1.answer, firstSentence(r1.answer));
    const r2 = await ask(q2, "2b rephrase");
    await shot("11-rephrase-answer");
    check(2, "rephrase: quick_search called, not a repeat", r2.tools.some((t) => /search/.test(t)), r2.tools);
    // An offer, then "sure".
    let offerer = OFFER.test(r2.answer) ? r2 : null;
    if (!offerer) {
      const r3 = await ask(process.env.Q_BAIT || "Who founded MemoraX?", "2c offer-bait");
      offerer = OFFER.test(r3.answer) ? r3 : null;
    }
    out.offer = offerer?.answer ?? null;
    if (offerer) {
      const rs = await ask("sure", "2d sure");
      await shot("12-sure-answer");
      const reAsk = /\?\s*$/.test(firstSentence(rs.answer)) || /(do you want me to|should i run|shall i run|would you like me to run)/i.test(firstSentence(rs.answer));
      check(2, '"sure" acts in the same turn (a tool call), no re-ask', rs.tools.length > 0 && !reAsk, { tools: rs.tools, first: firstSentence(rs.answer) });
    } else check(2, "an offer to say 'sure' to", false, "no offer in the answers");
    const rv = await ask("Any news on vertical AI startups?", "2e vertical AI news");
    await shot("13-vertical-ai");
    const isDef = /^(vertical ai (startups )?(are|is|means|refers)|vertical ai startups build)/i.test(rv.answer.trim());
    check(2, '"Any news on vertical AI startups?" runs a news search, not a definition', rv.tools.some((t) => /search/.test(t)) && !isDef, { tools: rv.tools, first: firstSentence(rv.answer) });
  }

  if (STEPS.has("2s")) {
    // An offer, then "sure" (the main step-2 sequence doesn't always end on an offer).
    if (!(await conv("c.state.get().sessionId"))) await play(1);
    const baits = (process.env.Q_BAITS || "Has MemoraX published a paper on how its system works?|What do outside experts say about the Agent Memory Leaderboard?").split("|");
    let offerer = null;
    for (const b of baits) { const r = await ask(b, "2s offer-bait"); if (OFFER.test(r.answer.split(/(?<=[.!?])\s+/).at(-1))) { offerer = r; break; } }
    out.offer = offerer?.answer ?? null;
    if (offerer) {
      const rs = await ask("sure", "2s sure");
      await shot("12-sure-answer");
      const reAsk = /(do you want me to|should i run|shall i run|would you like me to run)/i.test(firstSentence(rs.answer));
      check(2, '"sure" acts in the same turn (a tool call), no re-ask', rs.tools.length > 0 && !reAsk, { tools: rs.tools, first: firstSentence(rs.answer) });
    } else check(2, "an offer to say 'sure' to", false, "no offer in the answers");
  }

  if (STEPS.has("3")) {
    if (!(await conv("c.state.get().sessionId"))) await play(1);
    out.interestsBefore3 = interests();
    const r = await ask("What are my interests?", "3a my interests");
    await shot("20-my-interests");
    const labels = out.interestsBefore3.map((i) => i.label.toLowerCase());
    const hit = labels.filter((l) => r.answer.toLowerCase().includes(l.split(" ")[0].toLowerCase()));
    const deny = /(don't|do not|can't|cannot) (have|see|remember|know).{0,30}interest/i.test(r.answer);
    check(3, "reads the long-term list (labels), never denies knowing them", hit.length >= 3 && !deny, { hit, answer: r.answer });
    const DROP = process.env.DROP || "agent memory research";
    const LESS = process.env.LESS || "AI agents";
    const dropRow = out.interestsBefore3.find((i) => i.label.toLowerCase() === DROP.toLowerCase());
    const lessRow = out.interestsBefore3.find((i) => i.label.toLowerCase() === LESS.toLowerCase());
    const sigBefore = sql(`select count(*)::int as n from memory_signals where user_id='${UID}'`)[0].n;
    const ru = await ask(`Drop ${DROP}, add enterprise AI startups, and less of ${LESS}.`, "3b update interests");
    await shot("21-update-interests");
    const after = interests();
    out.interestsAfter3 = after;
    const gone = dropRow && !after.some((i) => i.id === dropRow.id);
    const added = after.find((i) => /enterprise ai/i.test(i.label));
    const lessAfter = lessRow && after.find((i) => i.id === lessRow.id);
    const want = lessRow ? Math.max(0.1, Number(lessRow.weight) / 2) : null;
    check(3, "update_interests called", ru.tools.some((t) => /update_interests|interests/.test(t)) || (gone && added), ru.tools);
    check(3, `"${DROP}" removed`, gone, dropRow);
    check(3, "enterprise AI startups added with weight >= 0.5", added && Number(added.weight) >= 0.5, added);
    check(3, `"${LESS}" halved with floor 0.1`, lessAfter && Math.abs(Number(lessAfter.weight) - want) < 0.002, { before: lessRow, after: lessAfter, want });
    const sentences = ru.answer.split(/(?<=[.!?])\s+/).filter(Boolean);
    check(3, "agent confirms in one sentence", sentences.length === 1, ru.answer);
    out.rows.signals3 = sql(`select type, payload, interest_hint, explicit, created_at from memory_signals where user_id='${UID}' order by created_at desc limit ${Math.max(1, sql(`select count(*)::int as n from memory_signals where user_id='${UID}'`)[0].n - sigBefore)}`);
  }

  if (STEPS.has("4")) {
    await goto("memory");
    await page.getByTestId("interest-edit").waitFor();
    const before = interests();
    out.interestsBefore4 = before;
    const sigBefore = sql(`select count(*)::int as n from memory_signals where user_id='${UID}'`)[0].n;
    const ask4 = process.env.MEM_TEXT || "Drop Nvidia, more on small modular reactor licensing, and add humanoid robots";
    await page.getByTestId("interest-edit-text").fill(ask4);
    await page.getByTestId("interest-edit-send").click();
    await page.waitForSelector('[data-testid="interest-edit"][data-status="review"], [data-testid="interest-edit"] [role="alert"]', { timeout: 60000 });
    const summary = await page.getByTestId("interest-edit-summary").textContent();
    const rows = await page.getByTestId("interest-change").evaluateAll((els) => els.map((e) => ({ op: e.dataset.op, text: e.innerText.replace(/\s+/g, " ") })));
    out.proposal = { text: ask4, summary, rows };
    await shot("30-memory-proposal");
    check(4, "propose shows a summary and a before/after list", !!summary && rows.length >= 3, out.proposal);
    // remove the "more" change
    const idx = rows.findIndex((r) => r.op === "more");
    const removeIdx = idx >= 0 ? idx : rows.length - 1;
    out.removed = rows[removeIdx];
    await page.getByTestId("interest-change-remove").nth(removeIdx).click();
    await sleep(300);
    const rows2 = await page.getByTestId("interest-change").evaluateAll((els) => els.map((e) => ({ op: e.dataset.op, text: e.innerText.replace(/\s+/g, " ") })));
    check(4, "one change removed from the list", rows2.length === rows.length - 1, rows2);
    await shot("31-memory-one-removed");
    await page.getByTestId("interest-edit-apply").click();
    await page.waitForSelector('[data-testid="interest-edit-done"], [data-testid="interest-edit"] [role="alert"]', { timeout: 30000 });
    await sleep(500);
    await shot("32-memory-applied");
    const shown = await page.getByTestId("interest").evaluateAll((els) => els.map((e) => e.querySelector(".interest-label")?.textContent));
    const after = interests();
    out.interestsAfter4 = after;
    out.shownAfter4 = shown;
    const smr0 = before.find((i) => /reactor/i.test(i.label));
    const smr1 = after.find((i) => /reactor/i.test(i.label));
    check(4, "list updated on the page (Nvidia gone, humanoid robots shown)", !shown.some((l) => /^Nvidia/.test(l || "")) && shown.some((l) => /humanoid/i.test(l || "")), shown);
    check(4, "DB: Nvidia removed, humanoid added (>= 0.5), the removed change not applied", !after.some((i) => /^nvidia$/i.test(i.label)) && after.some((i) => /humanoid/i.test(i.label) && Number(i.weight) >= 0.5) && (out.removed?.op !== "more" || Number(smr0?.weight) === Number(smr1?.weight)), { smr0, smr1, after });
    const sigs = sql(`select type, payload, interest_hint, explicit, source_surface, created_at from memory_signals where user_id='${UID}' order by created_at desc limit ${Math.max(1, sql(`select count(*)::int as n from memory_signals where user_id='${UID}'`)[0].n - sigBefore)}`.replace("source_surface, ", ""));
    out.rows.signals4 = sigs;
    check(4, "memory_signals audit rows for the applied changes (explicit)", sigs.length >= rows2.length && sigs.every((s) => s.explicit), sigs);
    // unclear request
    await page.getByTestId("interest-edit-text").fill("hmm, the thing from before");
    await page.getByTestId("interest-edit-send").click();
    await page.waitForFunction(() => { const e = document.querySelector('[data-testid="interest-edit"]'); return e && e.dataset.status === "editing" && document.querySelector('[data-testid="interest-edit-summary"]'); }, null, { timeout: 60000 }).catch(() => {});
    const q = await page.getByTestId("interest-edit-summary").textContent().catch(() => null);
    const status = await page.getByTestId("interest-edit").getAttribute("data-status");
    out.unclear = { q, status };
    await shot("33-memory-unclear");
    check(4, "unclear request shows the server's question, nothing to apply", status === "editing" && !!q && /\?/.test(q), out.unclear);
  }

  if (STEPS.has("5")) {
    await goto("today");
    await page.getByTestId("talk").waitFor();
    const n0 = sql("select count(*)::int as n from session_feedback")[0].n;
    await page.getByTestId("feedback-btn").click();
    await page.getByTestId("feedback-sheet").waitFor();
    await page.getByTestId("feedback-text").fill("The stop button is much better now");
    await page.getByTestId("feedback-send").click();
    await page.waitForSelector('[data-testid="feedback-sent"], [data-testid="feedback-sheet"] [role="alert"]', { timeout: 15000 });
    await shot("40-feedback-sent");
    const row = sql("select source, moment, topic, brief_id, text from session_feedback order by created_at desc limit 1")[0];
    out.rows.feedback = row;
    check(5, "feedback button: sent, row stored", sql("select count(*)::int as n from session_feedback")[0].n === n0 + 1 && row.text === "The stop button is much better now", row);
  }
} catch (e) {
  check("x", "driver error", false, String((e && e.stack) || e));
  await shot("zz-error").catch(() => {});
} finally {
  fs.writeFileSync(`${OUT}/live-${[...STEPS].join("")}-${new Date().toISOString().slice(11, 19).replace(/:/g, "")}.json`, JSON.stringify(out, null, 1));
  await ctx.close();
  const fails = out.checks.filter((c) => !c.ok).length;
  console.log(`\n${out.checks.length - fails}/${out.checks.length} checks passed`);
}

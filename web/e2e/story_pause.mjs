// Pause and resume with story recordings (one audio file per story, like real narrative briefs):
// the brief must come back at the sentence it was paused in, never at the start of the story or brief.
//   node e2e/story_pause.mjs
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { startMockServer } from "../mock/server.mjs";

const require = createRequire(import.meta.url);
let chromium;
for (const p of ["playwright", "/opt/node-tools/node_modules/playwright", process.env.PLAYWRIGHT_MODULE].filter(Boolean)) {
  try {
    ({ chromium } = require(p));
    break;
  } catch {
    /* next */
  }
}
const webDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const MOCK = 8811;
const WEB = 5211;
let failures = 0;
const check = (name, ok, detail = "") => {
  if (!ok) failures++;
  console.log(`${ok ? "  ok  " : "  FAIL"} ${name}${detail ? ` (${detail})` : ""}`);
};

const mock = await startMockServer({ port: MOCK, quiet: true, storyAudio: true });
process.env.BACKEND_URL = `http://localhost:${MOCK}`;
const { createServer } = await import("vite");
const vite = await createServer({
  root: webDir,
  configFile: path.join(webDir, "vite.config.ts"),
  server: { port: WEB, strictPort: true, host: "127.0.0.1" },
  logLevel: "warn",
});
await vite.listen();
const browser = await chromium.launch({ args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"] });
const page = await (await browser.newContext({ permissions: ["microphone"] })).newPage();
page.on("pageerror", (e) => console.log("    [pageerror]", e.message));
const st = () =>
  page.evaluate(() => {
    const c = window.__conv;
    const s = c.state.get();
    return { phase: s.phase, seg: s.segmentIndex, t: c.out.el.currentTime, paused: c.out.el.paused, pending: s.pendingResume };
  });
const playTo = (seg, secs) =>
  page.waitForFunction(
    ([n, t]) => window.__conv.state.get().segmentIndex === n && window.__conv.out.el.currentTime > t,
    [seg, secs],
    { timeout: 40000 },
  );

try {
  await page.goto(`http://127.0.0.1:${WEB}/?vad=energy&stt=browser`);
  await page.getByTestId("dev-login").click({ timeout: 5000 }).catch(() => {});
  await page.getByTestId("talk").waitFor({ timeout: 15000 });
  const segs = await page.evaluate(() => window.__conv.player.segments);
  const story = segs.findIndex((s) => (s.covers ?? []).length > 0);
  check("the brief has story recordings (one file covering several sentences)", story >= 0);
  const second = segs[story].starts_ms[1] / 1000; // where the story's second sentence starts

  await page.getByTestId("talk").click();
  await playTo(story, second + 1.5); // inside the story's second sentence
  const ctl = page.getByTestId("stop-control");
  await ctl.click();
  let s = await st();
  check("pause holds at the second sentence", s.phase === "paused" && s.paused && s.pending === segs[story].covers[0], JSON.stringify(s));
  await ctl.click();
  await page.waitForTimeout(300);
  s = await st();
  check(
    "play resumes at that sentence, not the story's or the brief's start",
    s.phase === "playing" && s.seg === story && s.t >= second - 0.1 && s.t < second + 1.2,
    JSON.stringify(s),
  );

  // Headphones / lock-screen pause and play: the same.
  await playTo(story, second + 1.5);
  await page.evaluate(() => window.__conv.mediaPause());
  await page.waitForTimeout(200);
  await page.evaluate(() => window.__conv.mediaPlay());
  await page.waitForTimeout(300);
  s = await st();
  check("headphones pause then play resumes at the same sentence", s.phase === "playing" && s.seg === story && s.t >= second - 0.1 && s.t < second + 1.2, JSON.stringify(s));

  // Reload mid-brief: the device remembers the story it was on.
  await page.reload();
  await page.getByTestId("talk").waitFor({ timeout: 15000 });
  s = await st();
  check("after a reload the brief is parked on the same story", s.seg === story, JSON.stringify(s));
} finally {
  await browser.close();
  await vite.close();
  await mock.close();
}
console.log(failures ? `${failures} check(s) failed` : "all checks passed");
process.exit(failures ? 1 : 0);

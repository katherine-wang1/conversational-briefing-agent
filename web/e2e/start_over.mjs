// "Start over" on the drive screen: after a reload part-way through, it plays the brief from the top.
//   node e2e/start_over.mjs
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
  // Get past the start of the brief, then reload: the drive screen offers Resume and Start over.
  await page.getByTestId("talk").click();
  await page.waitForFunction(() => window.__conv.state.get().segmentIndex >= 2, null, { timeout: 40000 });
  await page.reload();
  await page.getByTestId("talk").waitFor({ timeout: 15000 });
  await page.waitForFunction(() => window.__conv.state.get().phase === "ready", null, { timeout: 15000 });
  const before = await st();
  check("after a reload the brief is parked part-way through", before.seg >= 2, `segment ${before.seg}`);
  const btn = page.getByTestId("start-over");
  check("a Start over button is shown", await btn.isVisible());
  await btn.click();
  await page.waitForFunction(() => window.__conv.state.get().phase === "playing", null, { timeout: 10000 });
  await page.waitForTimeout(800);
  const after = await st();
  check("Start over plays from the first sentence", after.phase === "playing" && after.seg === 0, JSON.stringify(after));
  check("the button is gone while playing", !(await btn.isVisible().catch(() => false)));
} catch (e) {
  failures++;
  console.log("  FAIL", e.message);
} finally {
  await browser.close();
  await vite.close();
  await mock.close?.();
}
console.log(failures ? `${failures} failed` : "all passed");
process.exit(failures ? 1 : 0);

// Drive the AG-UI timeline page headlessly and save screenshots.
// Needs: day24 mock-server --fault-rate 0.05 (port 8001) and agui_timeline/server.py (port 8090).
// Usage: node agui_demo.mjs <screenshot dir>
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const out = process.argv[2];
mkdirSync(out, { recursive: true });
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
const errors = [];
page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
page.on("pageerror", (e) => errors.push(String(e)));
const shot = (name) => page.screenshot({ path: join(out, name) });
const status = () => page.textContent("#status");

await page.goto("http://127.0.0.1:8090/");
await page.waitForSelector("#case option", { state: "attached" });
const caseIds = await page.$$eval("#case option", (os) => os.map((o) => o.value));

// Investigate cases until one run shows a retried MCP call (fault rate makes this likely).
// Each case gets a fresh page, so a fresh threadId and a chat with only that case.
let picked = null;
for (const [n, id] of caseIds.entries()) {
  if (n > 0) {
    await page.reload();
    await page.waitForSelector("#case option", { state: "attached" });
  }
  await page.selectOption("#case", id);
  await page.click("#go");
  if (n === 0) {
    await page.waitForSelector("#timeline li .tool", { timeout: 15000 });
    await shot("06-agui-running.png");  // mid-run: tools arriving, status running
  }
  await page.waitForFunction(() => /done|error/.test(document.getElementById("status").textContent),
    null, { timeout: 30000 });
  await page.waitForFunction(() => !document.getElementById("go").disabled);
  const retried = await page.$$eval(".badge.retry", (b) => b.map((x) => x.textContent));
  console.log(id, (await status()).trim(), retried.length ? retried.join(" ") : "no retry");
  if (retried.length && (await status()).includes("done")) { picked = id; break; }
}
await page.$eval(".badge.retry", (b) => b.scrollIntoView({ block: "center" }));
await shot("07-agui-done-with-retries.png");

for (const q of ["hoàn bao nhiêu?", "ai chịu trách nhiệm?", "bằng chứng nào?"]) {
  const before = await page.$$eval(".msg.assistant", (m) => m.length);
  await page.fill("#q", q);
  await page.click("#send");
  await page.waitForFunction((n) => document.querySelectorAll(".msg.assistant").length > n
    && !document.getElementById("send").disabled, before);
  console.log("Q:", q, "->", await page.$$eval(".msg.assistant", (m) => m.at(-1).textContent));
}
await shot("08-agui-chat-follow-up.png");

console.log("picked", picked, "| tool rows", await page.$$eval("#timeline .tool", (t) => t.length),
  "| stats", await page.textContent("#stats"));
console.log("page errors:", errors.length ? errors : "none");
await browser.close();

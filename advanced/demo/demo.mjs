// Drive basic-host + case-review UI headlessly and save screenshots.
// Usage: node demo.mjs <screenshot dir>
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const out = process.argv[2];
mkdirSync(out, { recursive: true });
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1280, height: 1500 } });
const logs = [];
page.on("console", (m) => logs.push(`[${m.type()}] ${m.text()}`));

async function appFrame() {
  for (let i = 0; i < 60; i++) {
    for (const f of page.frames()) {
      try { if (await f.$("#picker")) return f; } catch {}
    }
    await page.waitForTimeout(250);
  }
  throw new Error("case-review view not found");
}
async function waitStatus(frame, text) {
  await frame.waitForFunction((t) => document.getElementById("status").textContent.includes(t),
    text, { timeout: 15000 });
}
const shot = (name) => page.screenshot({ path: join(out, name), fullPage: true });

await page.goto("http://localhost:8080/index.html");
const toolSelect = page.locator("form select").nth(1);
await toolSelect.locator("option[value=review_case]").waitFor({ state: "attached", timeout: 20000 });
await toolSelect.selectOption("review_case");
await page.locator("form textarea").fill('{"case_id": "L3A_MOCK_022"}');
await page.getByRole("button", { name: "Call Tool" }).click();

const app = await appFrame();
await waitStatus(app, "L3A_MOCK_022");
await app.waitForFunction(() => document.getElementById("picker").options.length > 50);
await page.waitForTimeout(800);
await shot("01-review-L3A_MOCK_022-data-conflict.png");

for (const [cid, name] of [["L3A_MOCK_007", "02-review-L3A_MOCK_007-insufficient.png"],
                           ["L3A_MOCK_005", "03-review-L3A_MOCK_005-unavailable.png"]]) {
  await app.selectOption("#picker", cid);
  await waitStatus(app, cid);
  await page.waitForTimeout(500);
  await shot(name);
}

await app.selectOption("#reason", "WRONG_RESPONSIBLE_PARTY");
await app.click("#flag");
await app.waitForFunction(() => document.getElementById("flagStatus").textContent.startsWith("Đã"),
  null, { timeout: 15000 });
await page.waitForTimeout(500);
await shot("04-flag-L3A_MOCK_005.png");
const first = await app.textContent("#flagStatus");
await app.click("#flag");  // same reason again: must not write a second line
await app.waitForFunction((prev) => document.getElementById("flagStatus").textContent !== "Đang ghi…"
  && document.getElementById("flagStatus").textContent.includes("không ghi trùng"), null,
  { timeout: 15000 });
await page.waitForTimeout(500);
await shot("05-flag-again-idempotent.png");
console.log("first flag:", first);
console.log("second flag:", await app.textContent("#flagStatus"));
console.log(logs.filter((l) => /error/i.test(l)).slice(0, 10).join("\n"));
await browser.close();

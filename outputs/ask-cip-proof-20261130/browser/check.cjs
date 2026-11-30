const fs = require("node:fs");
const { chromium } = require(process.env.CIP_PLAYWRIGHT_MODULE || "/opt/homebrew/lib/node_modules/@playwright/cli/node_modules/playwright");
const url = "http://127.0.0.1:18743";
const out = [];
const cases = [
  {question: "Who leads for groceries?", mode: "figures", message: "Retailer A led at 60.0%."},
  {question: "Which retailers?", mode: "choose", message: "Do you mean grocery retailers or nonfood retailers?"},
];
(async () => {
  const browser = await chromium.launch({headless: true, executablePath: process.env.CIP_CHROMIUM || "/Users/mohdsaeedafri/Library/Caches/ms-playwright/chromium_headless_shell-1248/chrome-headless-shell-mac-arm64/chrome-headless-shell"});
  try {
    for (const trial of cases) {
      for (const trialMode of ["raw", "normalized"]) {
        const page = await browser.newPage({extraHTTPHeaders: {"X-Proof-Mode": trialMode}});
        await page.route("**/*", r => r.request().url().startsWith(url + "/") ? r.continue() : r.abort());
        const errors = [];
        page.on("pageerror", e => errors.push(String(e)));
        await page.goto(url + "/ask");
        await page.getByRole("button", {name: "US", exact: true}).click();
        await page.getByRole("textbox", {name: "Your question"}).fill(trial.question);
        const response = page.waitForResponse(r => r.url().endsWith("/api/v1/ask") && r.request().method() === "POST");
        await page.getByRole("button", {name: "Ask", exact: true}).click();
        const posted = await response;
        const payload = await posted.json();
        await page.waitForFunction(text => document.querySelector("#render-error") || document.querySelector(".ask-headline")?.textContent?.trim() === text, trial.message, {timeout: 5000});
        out.push({question:trial.question, treatment:trialMode, http:posted.status(), request:posted.request().postDataJSON(),
                  mode:payload.mode, answer:payload.answer, suggestionsPresent:Array.isArray(payload.suggestions),
                  visible:await page.locator(".ask-headline").textContent({timeout:500}).then(text => text.trim() === trial.message).catch(() => false),
                  additionalNarrativeVisible:(await page.locator("body").innerText()).includes("Its previous-week share was"), errorText:await page.locator("#render-error").textContent({timeout:500}).catch(() => null), JSerrors:errors});
        await page.close();
      }
    }
  } finally {
    await browser.close();
    fs.writeFileSync(__dirname + "/browser-results.json", JSON.stringify(out, null, 2) + "\n");
  }
  for (const r of out) {
    if (r.http !== 200 || r.mode !== cases.find(c => c.question === r.question).mode) throw Error("Unexpected HTTP/API result");
    if (r.treatment === "raw" ? r.visible || !r.errorText?.includes("find") : !r.visible || r.errorText) throw Error("Unexpected React result");
  }
  console.log(JSON.stringify(out, null, 2));
})().catch(e => { console.error(e); process.exit(1); });

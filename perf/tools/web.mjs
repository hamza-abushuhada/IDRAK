// Lighthouse for public and signed-in pages, on a local production build.
// usage: LH=<folder with lighthouse> node web.mjs <mobile|desktop> <out name> /ar /ar/app/sales ...   (RUNS=3 for medians)
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import path from "node:path";

const here = import.meta.dirname, require = createRequire(path.join(process.env.LH, "x.js"));
const load = (n) => import(pathToFileURL(require.resolve(n)).href);
const { default: lighthouse, desktopConfig } = await load("lighthouse");
const puppeteer = (await load("puppeteer-core")).default;
const [form, name, ...pages] = process.argv.slice(2), runs = Number(process.env.RUNS || 1);
const WEB = process.env.WEB || "http://localhost:3000";
const session = JSON.parse(readFileSync(path.join(here, "out", "session.json"), "utf8"));
const browser = await puppeteer.launch({
  executablePath: "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", headless: true,
  args: ["--no-first-run", "--disable-extensions", "--disable-sync", "--disable-background-networking"],
});
const median = (a) => a.toSorted((x, y) => x - y)[Math.floor(a.length / 2)];
const out = {};
console.log("page".padEnd(34), "score   FCP   LCP   TBT   CLS  TTFB | requests  JS KB CSS KB font KB all KB | blocking  main-thread");
for (const p of pages) {
  const seen = [];
  for (let i = 0; i < runs; i++) {
    const page = await browser.newPage();
    await page.goto(`${WEB}/robots.txt`);
    await page.evaluate((s) => { localStorage.clear(); for (const [k, v] of Object.entries(s)) localStorage.setItem(k, v); }, p.includes("/app") ? session : {});
    const cdp = await page.createCDPSession();
    await cdp.send("Network.clearBrowserCache"); // the page that set the session must not warm the next one
    const flags = { disableStorageReset: true, onlyCategories: ["performance"], logLevel: "error" };
    const { lhr } = await lighthouse(WEB + p, flags, form === "desktop" ? desktopConfig : undefined, page);
    await page.close();
    if (lhr.runtimeError) { console.log(p, lhr.runtimeError.code); continue; }
    const a = lhr.audits, items = a["network-requests"].details.items;
    const size = (t) => items.filter((r) => t === "*" || r.resourceType === t).reduce((s, r) => s + (r.transferSize || 0), 0) / 1024;
    seen.push({
      score: lhr.categories.performance.score * 100, fcp: a["first-contentful-paint"].numericValue, lcp: a["largest-contentful-paint"].numericValue,
      tbt: a["total-blocking-time"].numericValue, cls: a["cumulative-layout-shift"].numericValue, ttfb: a["server-response-time"]?.numericValue ?? 0,
      requests: items.length, js: size("Script"), css: size("Stylesheet"), font: size("Font"), all: size("*"),
      blocking: (a["render-blocking-insight"]?.details?.items ?? a["render-blocking-resources"]?.details?.items ?? []).length, main: a["mainthread-work-breakdown"].numericValue, url: lhr.finalDisplayedUrl,
    });
  }
  if (!seen.length) continue;
  const m = Object.fromEntries(Object.keys(seen[0]).map((k) => [k, k === "url" ? seen[0].url : median(seen.map((s) => s[k]))]));
  out[p] = m;
  const f = (v, w, d = 0) => v.toFixed(d).padStart(w);
  console.log(p.padEnd(34), f(m.score, 5), f(m.fcp, 5), f(m.lcp, 5), f(m.tbt, 5), f(m.cls, 5, 3), f(m.ttfb, 5), "|", f(m.requests, 8), f(m.js, 6), f(m.css, 6), f(m.font, 7), f(m.all, 6), "|", f(m.blocking, 8), f(m.main, 12), m.url.endsWith(p) ? "" : `-> ${m.url}`);
}
await browser.close();
mkdirSync(path.join(here, "out"), { recursive: true });
writeFileSync(path.join(here, "out", `web-${name}-${form}.json`), JSON.stringify(out, null, 1));

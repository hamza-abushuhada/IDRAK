// Pictures of pages, and on a slow phone the time until the text and the chart are there.
// usage: LH=<folder> node shots.mjs <out name> /ar /ar/app/dashboard ...   (WEB=..., SLOW=1 for times, RUNS=3)
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import { readFileSync, mkdirSync } from "node:fs";
import path from "node:path";
const here = import.meta.dirname, require = createRequire(path.join(process.env.LH, "x.js"));
const puppeteer = (await import(pathToFileURL(require.resolve("puppeteer-core")).href)).default;
const [name, ...pages] = process.argv.slice(2), WEB = process.env.WEB || "http://localhost:3000", slow = !!process.env.SLOW, runs = Number(process.env.RUNS || 1);
const session = JSON.parse(readFileSync(path.join(here, "out", "session.json"), "utf8"));
const browser = await puppeteer.launch({ executablePath: "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", headless: true, args: ["--no-first-run", "--disable-extensions", "--force-prefers-reduced-motion"] });
const dir = path.join(here, "out", `shots-${name}`); mkdirSync(dir, { recursive: true });
const mid = (a) => { const b = a.filter((x) => x != null).sort((x, y) => x - y); return b.length ? Math.round(b[Math.floor(b.length / 2)]) : null; };
for (const p of pages) for (const form of slow ? ["mobile"] : ["mobile", "desktop"]) {
  const seen = { text: [], figures: [], chart: [], lcp: [], cls: [] }; let jumps = [];
  for (let i = 0; i < runs; i++) {
    const ctx = await browser.createBrowserContext(), page = await ctx.newPage(); page.setDefaultTimeout(60000);
    await page.setViewport(form === "mobile" ? { width: 412, height: 823, deviceScaleFactor: 1 } : { width: 1350, height: 940 });
    await page.goto(`${WEB}/robots.txt`);
    await page.evaluate((s) => { for (const [k, v] of Object.entries(s)) localStorage.setItem(k, v); }, p.includes("/app") ? session : {});
    await page.evaluateOnNewDocument(() => {
      window.__m = { cls: 0, jumps: [] };
      new PerformanceObserver((l) => { for (const e of l.getEntries()) window.__m.lcp = e.startTime; }).observe({ type: "largest-contentful-paint", buffered: true });
      new PerformanceObserver((l) => { for (const e of l.getEntries()) if (!e.hadRecentInput) { window.__m.cls += e.value; window.__m.jumps.push([+e.value.toFixed(3), Math.round(e.startTime), ...e.sources.slice(0, 3).map((s) => `${s.node?.nodeName}.${String(s.node?.className).slice(0, 50)} ${Math.round(s.previousRect.y)}+${Math.round(s.previousRect.height)}->${Math.round(s.currentRect.y)}+${Math.round(s.currentRect.height)}`)]); } }).observe({ type: "layout-shift", buffered: true });
      const look = () => { const m = window.__m; if (!m.chart && document.querySelector("canvas")) m.chart = performance.now(); if (!m.figures && [...document.querySelectorAll("main .num")].some((e) => /[0-9٠-٩]/.test(e.textContent))) m.figures = performance.now(); if (!m.text && document.querySelector("main h1")) m.text = performance.now(); requestAnimationFrame(look); };
      requestAnimationFrame(look);
    });
    if (slow) { const c = await page.createCDPSession(); await c.send("Network.enable"); await c.send("Network.emulateNetworkConditions", { offline: false, latency: 150, downloadThroughput: 1.6e6 / 8, uploadThroughput: 750e3 / 8 }); await c.send("Emulation.setCPUThrottlingRate", { rate: 4 }); }
    const net = new Map(), t0 = { v: 0 };
    if (process.env.TRACE && i === 0) {
      const c = await page.createCDPSession(); await c.send("Network.enable");
      c.on("Network.requestWillBeSent", (e) => { t0.v ||= e.timestamp; net.set(e.requestId, { u: e.request.url, s: e.timestamp, p: e.request.initialPriority, m: e.request.method }); });
      c.on("Network.loadingFinished", (e) => { const r = net.get(e.requestId); if (r) { r.e = e.timestamp; r.b = e.encodedDataLength; } });
    }
    const errors = []; page.on("pageerror", (e) => errors.push(e.message)); page.on("console", (m) => m.type() === "error" && errors.push(m.text().slice(0, 140)));
    await page.goto(WEB + p, { waitUntil: "networkidle0" }); await new Promise((r) => setTimeout(r, slow ? 500 : 2500));
    const m = await page.evaluate(() => window.__m);
    for (const k of Object.keys(seen)) seen[k].push(m[k]); jumps = m.jumps;
    if (i === 0 && !slow) await page.screenshot({ path: path.join(dir, `${p.replaceAll(/[/?=&]/g, "_")}-${form}.png`), fullPage: true });
    if (errors.length && i === 0) console.log("   console:", [...new Set(errors)].slice(0, 3));
    if (net.size) for (const r of net.values()) if (r.m !== "OPTIONS" && (r.b > 15000 || r.u.includes(":8099"))) console.log("     ", String(Math.round((r.s - t0.v) * 1000)).padStart(5), "->", String(Math.round(((r.e ?? t0.v) - t0.v) * 1000)).padStart(5), r.p.padEnd(8), String(Math.round((r.b ?? 0) / 1024)).padStart(4), "KB", r.u.replace(/^https?:..[^/]+/, "").slice(0, 70));
    await ctx.close();
  }
  console.log(`${name} ${p} ${form}`.padEnd(46), "heading", mid(seen.text), "figures", mid(seen.figures), "chart", mid(seen.chart), "lcp", mid(seen.lcp), "cls", Math.max(...seen.cls).toFixed(3), process.env.JUMPS ? "\n" + jumps.filter((j) => j[0] > 0.01).map((j) => "      " + j.join(" | ")).join("\n") : "");
}
await browser.close();

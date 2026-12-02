// node tools/screenshot.cjs <url> <out.png> — phone-sized screenshot of the top of an article (headless Chromium)
const { chromium } = require(process.env.PW_CORE);
(async () => {
  const [url, out] = process.argv.slice(2);
  const b = await chromium.launch({ executablePath: process.env.PW_CHROME || undefined });
  try {
    const p = await b.newPage({ viewport: { width: 540, height: 960 }, deviceScaleFactor: 2,
      userAgent: "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Mobile Safari/537.36" });
    await p.goto(url, { waitUntil: "domcontentloaded", timeout: 25000 });
    await p.waitForTimeout(2500);
    // cookie banners / sticky bars hide the article: drop every fixed or sticky element
    await p.evaluate(() => document.querySelectorAll("body *").forEach(e => {
      const pos = getComputedStyle(e).position; if (pos === "fixed" || pos === "sticky") e.remove(); }));
    await p.screenshot({ path: out, clip: { x: 0, y: 0, width: 540, height: 1900 }  , fullPage: true });
  } finally { await b.close(); }
})().catch(e => { console.error(String(e).slice(0, 200)); process.exit(1); });

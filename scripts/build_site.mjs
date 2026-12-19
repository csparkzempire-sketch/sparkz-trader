// Builds the Vercel website (the SPARKZ front door) into site-dist/: site/* plus the shared public pages and icons
// from web-shared/, a config.js holding your SPARKZ address, robots.txt and sitemap.xml.
//
//   SPARKZ_SERVER_URL=https://sparkz.yourdomain.com node scripts/build_site.mjs
//
// On Vercel, SPARKZ_SERVER_URL is set in Settings > Environment Variables (a redeploy picks up a change). Without
// it the site explains how to connect. The sitemap uses VERCEL_PROJECT_PRODUCTION_URL (set by Vercel) or SITE_URL.
import { copyFileSync, mkdirSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const OUT = join(ROOT, "site-dist");

export function serverUrl(raw) {
  const v = String(raw || "").trim().replace(/\/+$/, "");
  return /^https:\/\/[a-z0-9.-]+\.[a-z]{2,63}$/i.test(v) ? v.toLowerCase() : "";
}

function copyDir(from, to, skip = new Set()) {
  mkdirSync(to, { recursive: true });
  for (const name of readdirSync(from)) {
    if (skip.has(name)) continue;
    const src = join(from, name);
    if (statSync(src).isDirectory()) copyDir(src, join(to, name));
    else copyFileSync(src, join(to, name));
  }
}

const raw = process.env.SPARKZ_SERVER_URL || "";
const server = serverUrl(raw);
if (raw && !server) console.warn(`SPARKZ_SERVER_URL=${JSON.stringify(raw)} is not an https address such as https://sparkz.yourdomain.com: ignored.`);
rmSync(OUT, { recursive: true, force: true });
copyDir(join(ROOT, "web-shared"), OUT, new Set(["README.md"]));
copyDir(join(ROOT, "site"), OUT);
writeFileSync(join(OUT, "config.js"), `window.SPARKZ_SERVER = ${JSON.stringify(server)};\n`);

const site = (process.env.SITE_URL || (process.env.VERCEL_PROJECT_PRODUCTION_URL ? `https://${process.env.VERCEL_PROJECT_PRODUCTION_URL}` : "")).replace(/\/+$/, "");
let robots = "User-agent: *\nAllow: /\n";
if (site) {
  robots += `\nSitemap: ${site}/sitemap.xml\n`;
  const today = new Date().toISOString().slice(0, 10);
  const urls = ["/", "/privacy", "/terms"].map((p) => `  <url><loc>${site}${p}</loc><lastmod>${today}</lastmod></url>`).join("\n");
  writeFileSync(join(OUT, "sitemap.xml"), `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls}\n</urlset>\n`);
}
writeFileSync(join(OUT, "robots.txt"), robots);
console.log(`site-dist built: SPARKZ server ${server || "(not set: the page explains how to connect)"}`);

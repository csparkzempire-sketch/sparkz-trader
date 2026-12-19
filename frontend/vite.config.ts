import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import type { Plugin } from "vite";

/** Public pages search engines may index; the app's own routes are listed in vercel.json too. */
const PAGES = ["/", "/overview", "/market", "/prediction", "/backtest", "/trades", "/paper", "/research", "/risk", "/model-lab",
  "/privacy", "/terms"];

/** Writes robots.txt and sitemap.xml into the build. The sitemap needs the site's full address: on Vercel it comes
 * from VERCEL_PROJECT_PRODUCTION_URL automatically; elsewhere set SITE_URL (e.g. https://example.com). */
function seoFiles(): Plugin {
  const raw = process.env.SITE_URL || (process.env.VERCEL_PROJECT_PRODUCTION_URL ? `https://${process.env.VERCEL_PROJECT_PRODUCTION_URL}` : "");
  const site = raw.replace(/\/$/, "");
  const today = new Date().toISOString().slice(0, 10);
  return {
    name: "sparkz-seo-files",
    apply: "build",
    generateBundle() {
      let robots = "User-agent: *\nAllow: /\nDisallow: /api/\n";
      if (site) {
        robots += `\nSitemap: ${site}/sitemap.xml\n`;
        const urls = PAGES.map((p) => `  <url><loc>${site}${p === "/" ? "/" : p}</loc><lastmod>${today}</lastmod></url>`).join("\n");
        this.emitFile({ type: "asset", fileName: "sitemap.xml",
          source: `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls}\n</urlset>\n` });
      }
      this.emitFile({ type: "asset", fileName: "robots.txt", source: robots });
    },
  };
}

export default defineConfig({
  plugins: [react(), seoFiles()],
  define: { __APP_VERSION__: JSON.stringify(process.env.npm_package_version ?? "") },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
});

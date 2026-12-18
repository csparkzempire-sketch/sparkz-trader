# web-shared

One source for the public pages and files used by BOTH websites:

- `frontend/` (the research site deployed on Vercel)
- `SPARKZ-TRADER-V2/frontend/` (the SPARKZ dashboard and phone app)

Files: `privacy.html`, `terms.html`, `404.html`, `site.css` (their styles), `consent.js` (cookie / analytics consent
banner), `og-image.png` (1200x630 social preview), `favicon.svg`, `favicon-32.png`, `apple-touch-icon.png`.

Edit them here, then copy them into both sites' `public/` folders:

    python scripts/sync_web_shared.py

`SPARKZ-TRADER-V2/backend/tests/test_web_shared.py` fails when a copy differs from this folder.

## Launch checklist: where each item lives

| Item | Research site (`frontend/`, Vercel) | Dashboard (`SPARKZ-TRADER-V2/`) |
|---|---|---|
| Privacy policy, terms, 404 page | `/privacy`, `/terms`, `404.html` (Vercel serves it with a 404 status) | same pages; the server answers unknown addresses with 404.html and a 404 status |
| Cookie consent | `consent.js` banner; analytics loads only after **Accept** | same; not shown on your own PC (analytics never runs there) |
| Analytics | Vercel Web Analytics: **switch it on in the Vercel project (Analytics tab)** | none (a private dashboard) |
| HTTPS | Vercel redirects http to https; `vercel.json` adds HSTS | `app/web.py`: http through a public proxy (Cloudflare tunnel) redirects to https, plus HSTS; local http stays as it is (`FORCE_HTTPS=off` disables) |
| Meta titles, descriptions, social image, favicon | `index.html` + per-page titles in `App.tsx` | `index.html`, `mobile.html`, per-page titles in `App.tsx`; `noindex` (private) |
| Sitemap, robots.txt | generated at build (`vite.config.ts`) from `VERCEL_PROJECT_PRODUCTION_URL` or `SITE_URL` | served by the backend from the visitor's address; only `/privacy` and `/terms` are indexable |
| Secrets | `scripts/check_frontend_secrets.py` runs in CI after every build | same |
| Spam protection | no public forms | login forms have a hidden spam-trap field; the server also locks an address after 5 wrong passwords |

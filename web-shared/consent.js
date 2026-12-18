/* SPARKZ cookie / analytics consent banner (shared by every SPARKZ page; source: web-shared/consent.js).
   SPARKZ sets no cookies. With the visitor's OK it loads Vercel Web Analytics (cookie-free page counts) on public
   hosts; it never loads on a local address (your own PC or home network), so the banner isn't shown there
   (the Cookie settings link still opens it). The choice is kept in localStorage
   ("sparkz-consent" = "yes" | "no"). Any element with data-cookie-settings re-opens the banner. */
(function () {
  "use strict";
  var KEY = "sparkz-consent";
  function read() { try { return localStorage.getItem(KEY); } catch (e) { return null; } }
  function save(v) { try { localStorage.setItem(KEY, v); } catch (e) { /* private mode: asked again next time */ } }
  function isLocal(h) {
    return h === "localhost" || h === "[::1]" || h === "" || /^127\./.test(h) || /^10\./.test(h) || /^192\.168\./.test(h) ||
      /^172\.(1[6-9]|2\d|3[01])\./.test(h) || /\.local$/.test(h);
  }
  function loadAnalytics() {
    if (window.__sparkzAnalytics || isLocal(location.hostname)) return;
    window.__sparkzAnalytics = true;
    window.va = window.va || function () { (window.vaq = window.vaq || []).push(arguments); };
    var s = document.createElement("script");
    s.defer = true;
    s.src = "/_vercel/insights/script.js";
    document.head.appendChild(s);
  }
  var CSS = ".szc{position:fixed;left:12px;right:12px;bottom:calc(12px + env(safe-area-inset-bottom,0px));z-index:2147483000;" +
    "max-width:560px;margin:0 auto;background:#120d0e;color:#f0eae8;border:1px solid #6b3a3c;box-shadow:0 8px 30px rgba(0,0,0,.6);" +
    "padding:14px 16px;font:14px/1.5 system-ui,-apple-system,'Segoe UI',Roboto,sans-serif}" +
    ".szc p{margin:0 0 10px}.szc a{color:#ff8f87;text-decoration:underline;text-underline-offset:2px}.szc .b{display:flex;flex-wrap:wrap;gap:8px}" +
    ".szc button{font:600 14px system-ui,-apple-system,'Segoe UI',sans-serif;padding:9px 16px;cursor:pointer;border:1px solid #6b3a3c;" +
    "background:transparent;color:#f0eae8;min-height:40px}.szc button.y{background:#e6242a;border-color:#e6242a;color:#fff}" +
    ".szc button:focus-visible{outline:2px solid #ff8f87;outline-offset:2px}";
  function close(el) { if (el && el.parentNode) el.parentNode.removeChild(el); }
  function banner() {
    if (document.getElementById("sparkz-consent")) return;
    if (!document.getElementById("sparkz-consent-css")) {
      var st = document.createElement("style"); st.id = "sparkz-consent-css"; st.textContent = CSS; document.head.appendChild(st);
    }
    var el = document.createElement("div");
    el.id = "sparkz-consent"; el.className = "szc"; el.setAttribute("role", "region"); el.setAttribute("aria-label", "Cookie choices");
    el.innerHTML = "<p><strong>Your privacy.</strong> SPARKZ sets no advertising or tracking cookies. With your OK we count " +
      "page visits with Vercel Web Analytics (no cookies, no personal profile). <a href=\"/privacy\">Privacy policy</a></p>" +
      "<div class=\"b\"><button type=\"button\" class=\"y\">Accept</button><button type=\"button\" class=\"n\">Decline</button></div>";
    el.querySelector(".y").onclick = function () { save("yes"); close(el); loadAnalytics(); };
    el.querySelector(".n").onclick = function () { save("no"); close(el); };
    document.body.appendChild(el);
  }
  window.sparkzConsent = { open: banner, value: read };
  document.addEventListener("click", function (e) {
    var t = e.target && e.target.closest ? e.target.closest("[data-cookie-settings]") : null;
    if (t) { e.preventDefault(); banner(); }
  });
  var v = read();
  if (v === "yes") loadAnalytics();
  else if (v !== "no" && !isLocal(location.hostname)) {   // on your own PC analytics never runs: nothing to ask
    if (document.body) banner(); else document.addEventListener("DOMContentLoaded", banner);
  }
})();

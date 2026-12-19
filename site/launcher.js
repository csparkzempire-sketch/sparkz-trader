/* SPARKZ front door: asks the user's SPARKZ server (window.SPARKZ_SERVER, set at build time from the Vercel
   variable SPARKZ_SERVER_URL) whether it is online (GET /api/ping), then opens it: the phone app on phones, the
   dashboard elsewhere. ?stay=1 keeps this page open instead of opening SPARKZ. */
(function () {
  "use strict";
  var server = String(window.SPARKZ_SERVER || "").replace(/\/+$/, "");
  var $ = function (id) { return document.getElementById(id); };
  var phone = window.matchMedia && window.matchMedia("(max-width: 760px), (pointer: coarse)").matches;
  var stay = /[?&]stay=1\b/.test(location.search);
  function show(id) { ["checking", "online", "offline", "setup"].forEach(function (s) { $(s).hidden = s !== id; }); }
  if (!/^https:\/\/[^/]+$/.test(server)) { show("setup"); return; }
  var main = server + (phone ? "/app" : "/"), other = server + (phone ? "/" : "/app");
  $("open").href = main; $("direct").href = main;
  $("other").href = other; $("other").textContent = phone ? "Full dashboard" : "Phone app";
  function check() {
    show("checking");
    var done = false, timer = setTimeout(function () { if (!done) { done = true; show("offline"); } }, 9000);
    fetch(server + "/api/ping", { cache: "no-store", mode: "cors" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (done) return; done = true; clearTimeout(timer);
        if (!d || !d.ok) { show("offline"); return; }
        if (d.version) $("version").textContent = " · version " + d.version;
        show("online");
        if (stay) { $("opening").textContent = "Click to open it. It asks for your dashboard password."; return; }
        setTimeout(function () { location.href = main; }, 900);
      })
      .catch(function () { if (!done) { done = true; clearTimeout(timer); show("offline"); } });
  }
  $("retry").onclick = check;
  check();
})();

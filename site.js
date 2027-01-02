/* Shared helpers and the top navigation for every page of Open Illinois. */
(function () {
  var Site = {};
  Site.NAME = "Open Illinois";
  Site.REPO = "https://github.com/aaronneallucas/OpenIllinois";   /* change if the repository has another name */
  Site.HEX = {dY: "#1f4e9c", dN: "#8fb4e8", rY: "#b21f1f", rN: "#eba0a0", iY: "#5b2a86", iN: "#b99ad6", P: "#8a8a8a", VAC: "#ffffff"};
  Site.PARTY = {D: "Democratic", R: "Republican", I: "Independent"};

  Site.esc = function (s) {
    return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) { return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]; });
  };
  Site.ordinal = function (n) {
    var v = n % 100, s = (v >= 11 && v <= 13) ? "th" : ({1: "st", 2: "nd", 3: "rd"}[n % 10] || "th");
    return n + s;
  };
  Site.fmtDate = function (d) {
    if (!d) return "";
    var m = /^(\d{4})-(\d\d)-(\d\d)/.exec(d), t = m ? new Date(+m[1], +m[2] - 1, +m[3]) : new Date(d);
    return isNaN(t) ? d : t.toLocaleDateString(undefined, {year: "numeric", month: "short", day: "numeric"});
  };
  /* each file is asked for once per page, and the browser's own cache is used between pages */
  var FILES = {};
  Site.json = function (path, fresh) {
    if (!FILES[path]) FILES[path] = fetch(path, fresh ? {cache: "no-cache"} : undefined).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    });
    return FILES[path];
  };
  /* the same, with a stand-in when the file isn't there */
  Site.tryJson = function (path, other) { return Site.json(path).catch(function () { return other; }); };
  Site.qs = function () { return new URLSearchParams(location.search); };
  Site.chamberName = function (c) { return c === "senate" ? "Senate" : "House"; };
  Site.clip = function (s, n) { s = String(s || ""); return s.length > n ? s.slice(0, n - 1).replace(/\s+\S*$/, "") + "…" : s; };
  Site.pct = function (n, d) { return d ? (100 * n / d).toFixed(1) + "%" : "—"; };

  /* ---------- General Assemblies ---------- */
  Site.assemblies = function () {
    if (!Site._a) Site._a = Site.json("data/assemblies.json", true).catch(function () { return {latest: 104, assemblies: [{ga: 104, years: "2025–2027", start: "2025-01-08", state: "current", totals: {}}]}; });
    return Site._a;
  };
  /* the General Assembly a page is about: ?ga=, or the one a roll call's id starts with, or the latest */
  Site.pickGA = async function () {
    var a = await Site.assemblies(), q = parseInt(Site.qs().get("ga"), 10) || +((/^(\d{3})00[A-Z]/.exec(Site.qs().get("id") || "") || [])[1] || 0);
    var hit = a.assemblies.filter(function (x) { return x.ga === q; })[0];
    return hit || a.assemblies.filter(function (x) { return x.ga === a.latest; })[0] || a.assemblies[0];
  };
  /* a menu to see the same page for another General Assembly; has(g) says whether there is anything to show for it */
  Site.gaPicker = async function (g, has) {
    var a = await Site.assemblies(), list = a.assemblies.filter(function (x) { return x.ga === g.ga || !has || has(x); }), h1 = document.querySelector("h1");
    if (list.length < 2 || !h1 || document.getElementById("gapick")) return;
    var w = document.createElement("div");
    w.className = "gapick";
    w.innerHTML = '<label>General Assembly <select id="gapick">' + list.map(function (x) {
      return '<option value="' + x.ga + '"' + (x.ga === g.ga ? " selected" : "") + ">" + Site.ordinal(x.ga) + " (" + x.years + ")" + (x.state === "next" ? " — starts " + Site.fmtDate(x.start) : "") + "</option>";
    }).join("") + "</select></label>";
    h1.insertAdjacentElement("afterend", w);
    document.getElementById("gapick").onchange = function () { var q = Site.qs(); q.set("ga", this.value); q.delete("committee"); location.search = "?" + q; };
  };
  /* "No floor votes yet in the 105th", with a link to the General Assembly before it */
  Site.nothingYet = async function (g, what, href) {
    var a = await Site.assemblies(), p = a.assemblies.filter(function (x) { return x.ga < g.ga; })[0];
    return '<p class="small">No ' + what + " yet in the " + Site.gaName(g.ga) + (g.state === "next" ? ", which starts " + Site.fmtDate(g.start) : "") + "." +
      (p ? ' <a href="' + href(p.ga) + '">See the ' + Site.ordinal(p.ga) + "</a>" : "") + "</p>";
  };
  Site.gaName = function (ga) { return Site.ordinal(ga) + " General Assembly"; };
  Site.gaStart = function (g) { return Date.parse((g && g.start) || "2025-01-08"); };

  /* ---------- links ---------- */
  Site.pid = function (id) { return String(id || "").split("/").pop(); };
  Site.memberHref = function (id, ga, ch) { return "member.html?id=" + encodeURIComponent(Site.pid(id)) + (ga ? "&ga=" + ga : "") + (ch ? "&chamber=" + ch : ""); };
  Site.voteHref = function (ga, id) { return "vote.html?ga=" + ga + "&id=" + encodeURIComponent(id); };
  Site.billHref = function (ga, b) { return "bill.html?ga=" + ga + "&b=" + encodeURIComponent(b); };
  Site.billLabel = function (b) { var m = String(b || "").match(/^([A-Z]+)\s*(\d+)$/); return m ? m[1] + " " + m[2] : String(b || ""); };
  Site.billParts = function (b) { var m = String(b || "").toUpperCase().replace(/\s+/g, "").match(/^([A-Z]+)0*(\d+)$/); return m ? {ty: m[1], n: +m[2]} : null; };
  Site.TYPES = {HB: "House Bills", SB: "Senate Bills", HR: "House Resolutions", SR: "Senate Resolutions", HJR: "House Joint Resolutions",
    SJR: "Senate Joint Resolutions", HJRCA: "House Joint Resolutions (Constitutional Amendment)", SJRCA: "Senate Joint Resolutions (Constitutional Amendment)",
    AM: "Senate Appointment Messages", EO: "Executive Orders", JSR: "Joint Session Resolutions"};
  Site.STATUS = {law: ["Became law", "law"], passed: ["Passed both chambers", "passed"], passed1: ["Passed one chamber", "passed1"],
    vetoed: ["Vetoed", "vetoed"], adopted: ["Adopted", "adopted"], introduced: ["Introduced", "introduced"]};
  Site.statusPill = function (st) { var s = Site.STATUS[st] || [st || "", "introduced"]; return '<span class="st ' + s[1] + '">' + Site.esc(s[0]) + "</span>"; };
  Site.resultPill = function (r) {
    var t = String(r || "").toLowerCase();
    if (!t) return null;
    if (/fail|lost|reject|not adopted|defeat/.test(t)) return {text: "FAILED", c: "n", known: true};
    if (/pass|adopt|concur|override|approv|agreed/.test(t)) return {text: "PASSED", c: "y", known: true};
    return {text: String(r).toUpperCase(), c: "g", known: false};
  };

  /* one bill's record, and what its page shows besides it (status, roll calls, hearings, lobbying); 50 bills to a file */
  function billFile(kind) {
    return async function (ga, b) {
      var p = Site.billParts(b);
      return p ? (await Site.tryJson("data/ga/" + ga + "/" + kind + "/" + p.ty + "-" + Math.floor((p.n - 1) / 50) + ".json", {}))[String(p.n)] || null : null;
    };
  }
  Site.bill = billFile("bills");
  Site.billExtra = billFile("billx");
  /* one floor vote; v = {member id: code}, dist = {member id: district}. Its id is the name of ilga.gov's roll call PDF,
     e.g. 10400HB0022_04092025_023000T; files hold the roll calls of 100 bills. */
  Site.vote = async function (ga, id) {
    id = String(id);
    if (!/^\d{3}00[A-Z]/.test(id)) id = (await Site.tryJson("data/ga/" + ga + "/vote_idmap.json", {}))[id] || id;   /* a link from before the site used ilga.gov's ids */
    var m = /^\d{3}00([A-Z]+?)0*(\d+)/.exec(id);
    if (!m) return null;
    var r = (await Site.tryJson("data/ga/" + ga + "/votes/" + m[1] + "-" + Math.floor((parseInt(m[2], 10) - 1) / 100) + ".json", {}))[id];
    if (!r) return null;
    var o = Object.assign({}, r), v = {}, dist = {};
    Object.keys(r.v || {}).forEach(function (u) { var pid = "ocd-person/" + u; v[pid] = r.v[u][0]; if (r.v[u][1]) dist[pid] = r.v[u][1]; });
    o.v = v; o.dist = dist;
    return o;
  };
  /* one member in one General Assembly: {sp, co: bills sponsored and cosponsored, vec: {chamber: one letter per roll call, oldest first}} */
  Site.memberFile = function (ga, id) { return Site.tryJson("data/ga/" + ga + "/members/" + Site.pid(id) + ".json", {sp: [], co: [], vec: {}}); };
  /* contact details, and every General Assembly the member appears in */
  Site.person = async function (id) { var u = Site.pid(id); return (await Site.tryJson("data/people/" + u.charAt(0) + ".json", {}))[u] || {}; };
  /* ---------- synopses: as introduced and amendments (from the bill status files on ilga.gov) ---------- */
  /* -> {intro: text, amends: [{title, ch, num, cc, text, status: adopted|tabled|pending, date}]} or null when not collected */
  Site.synopsis = function (b) {
    if (!b || !b.sy) return null;
    var out = {intro: "", amends: []}, acts = b.ac || [];
    b.sy.forEach(function (x) {
      var t = x[0] || "";
      if (!t || /^Synopsis/i.test(t)) { if (!out.intro) out.intro = x[1]; return; }
      var m = t.match(/^(House|Senate)?\s*(Committee|Floor)?\s*Amendment No\.?\s*(\d+)/i), cc = t.match(/Conference Committee Report No\.?\s*(\d+)/i);
      var a = {title: t, text: x[1], ch: m && m[1] ? m[1] : "", num: m ? +m[3] : cc ? +cc[1] : 0, cc: !!cc, status: "pending", date: ""};
      var esc = t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/\s+/g, "\\s+");
      acts.forEach(function (ac) {
        var d = ac[2] || "";
        if (!new RegExp(esc + "(?!\\d)", "i").test(d)) return;
        if (/\bAdopted\b/i.test(d) && !/Recommend|Be Adopted|Do Adopt|Motion/i.test(d)) { if (a.status !== "adopted") { a.status = "adopted"; a.date = ac[0]; } }
        else if (/Tabled|Withdrawn|Postponed/i.test(d) && a.status !== "adopted") { a.status = "tabled"; a.date = ac[0]; }
      });
      out.amends.push(a);
    });
    return out;
  };
  /* a synopsis is one paragraph; the line breaks in ilga.gov's files are only wrapping. Long ones get a "See more" button. */
  Site.synText = function (t, limit) {
    t = String(t || "").replace(/\s*\n\s*/g, " ").replace(/\s{2,}/g, " ").trim();
    limit = limit || 650;
    if (t.length <= limit + 150) return '<p class="syn">' + Site.esc(t) + "</p>";
    var cut = t.lastIndexOf(". ", limit);
    if (cut < limit * 0.6) cut = t.lastIndexOf(" ", limit);
    return '<p class="syn">' + Site.esc(t.slice(0, cut + 1)) + '<span class="synmore" hidden> ' + Site.esc(t.slice(cut + 1).trim()) + "</span>" +
      ' <button type="button" class="seemore" onclick="var m=this.previousElementSibling,o=m.hidden;m.hidden=!o;this.textContent=o?\'See less\':\'See more\'">See more</button></p>';
  };
  Site.amendStatus = function (a) {
    return a.status === "adopted" ? '<span class="st law">Adopted' + (a.date ? " " + Site.fmtDate(a.date) : "") + "</span>" :
      a.status === "tabled" ? '<span class="st introduced">Tabled or withdrawn</span>' : '<span class="st introduced">Not adopted</span>';
  };
  /* what a roll call was on: the amendment or report it concerned, or the bill with every amendment adopted by then */
  Site.voteSubject = function (b, v) {
    var s = Site.synopsis(b);
    if (!s) return null;
    var m = String(v.m || ""), num = (m.match(/(?:Amendment|Report)\s*(?:No\.?)?\s*(\d+)/i) || [])[1], cham = v.ch === "senate" ? "Senate" : "House", other = v.ch === "senate" ? "House" : "Senate";
    if (num) {
      num = +num;
      var cc = /Conference/i.test(m), concur = /Concur/i.test(m) && !cc;
      var hit = s.amends.filter(function (a) { return a.num === num && (cc ? a.cc : !a.cc && (!a.ch || a.ch === (concur ? other : cham))); })[0] ||
        s.amends.filter(function (a) { return a.num === num && a.cc === cc; })[0];
      if (hit) return {kind: "amendment", amend: hit, s: s};
    }
    var day = String(v.date || "").slice(0, 10);
    return {kind: "bill", s: s, adopted: s.amends.filter(function (a) { return a.status === "adopted" && (!a.date || a.date <= day); })};
  };

  /* members directory for a GA: {list, byId (full id), byPid (short id)} */
  var DIRS = {};
  Site.directory = function (ga) {
    if (!DIRS[ga]) DIRS[ga] = Site.json("data/ga/" + ga + "/directory.json").then(function (d) {
      var o = {list: d.members || [], byId: {}, byPid: {}};
      /* a member who served in both chambers has two entries; byId / byPid hold the current (or latest) one, all = every entry */
      o.all = {};
      o.list.forEach(function (m) {
        var k = Site.pid(m.id);
        (o.all[k] = o.all[k] || []).push(m);
        var cur = o.byPid[k];
        if (!cur || (m.cur && !cur.cur) || (!cur.cur && !m.cur && String(m.to || "9") > String(cur.to || "9"))) { o.byPid[k] = m; o.byId[m.id] = m; }
      });
      o.entry = function (id, ch) { var e = o.all[Site.pid(id)] || []; return e.filter(function (m) { return m.ch === ch; })[0] || o.byPid[Site.pid(id)]; };
      return o;
    }).catch(function () { return {list: [], byId: {}, byPid: {}}; });
    return DIRS[ga];
  };
  Site.who = function (m) { return m ? (m.ch === "senate" ? "Sen. " : "Rep. ") + m.n : ""; };
  Site.badge = function (p) { return p ? '<span class="badge ' + Site.esc(p) + '">' + Site.esc(p) + "</span>" : ""; };

  /* ---------- committee hearings and witness slips (ilga.gov) ---------- */
  function hpath(ga) { return "data/ga/" + ga + "/hearings/"; }
  Site.hearingList = function (ga) { return Site.tryJson(hpath(ga) + "list.json", null); };
  Site.hearingFind = function (ga) { return Site.tryJson(hpath(ga) + "find.json", {}); };
  Site.hearing = async function (ga, id) { return (await Site.tryJson(hpath(ga) + "d/" + Math.floor(parseInt(id, 10) / 20) + ".json", {}))[id] || null; };
  /* file number part of a hearing's witness slips: {document: {p, o, n: slips, f: flags}, _n: names} */
  Site.slips = function (ga, hid, part) { return Site.tryJson(hpath(ga) + "slips/" + hid + (part ? "-" + part : "") + ".json", {}); };
  Site.lobbySummary = function (ga) { return Site.tryJson(hpath(ga) + "lobby_summary.json", {}); };
  /* slips that matched one lobbyist ("l"), entity ("e") or client ("c"): {rows, t: bill titles, n: lobbyists' names} */
  Site.byLobby = async function (ga, t, id) { var j = await Site.tryJson(hpath(ga) + "by/" + t + (parseInt(id, 10) % 32) + ".json", {}); return {rows: j[t + id] || [], t: j._t || {}, n: j._n || {}}; };
  Site.hearingHref = function (ga, id) { return "hearing.html?ga=" + ga + "&id=" + encodeURIComponent(id); };
  Site.POS = {p: ["Proponent", "cy"], o: ["Opponent", "cn"], n: ["No position", "cg"]};
  /* flag = [lobbyist id, level (2 = name and organization match, 1 = name only, 0 = organization only), entity id ("c..." = client)] */
  Site.slipBadge = function (f) {
    if (!f) return "";
    var h = "";
    if (f[0]) h += '<a class="lb' + (f[1] === 2 ? "" : " maybe") + '" href="' + Site.lobbyHref("l", f[0]) + '" title="' +
      (f[1] === 2 ? "Same name as a registered lobbyist, and the organization matches one they lobby for" : "Same name as a registered lobbyist; may be a different person") + '">' + (f[1] === 2 ? "Registered lobbyist" : "Lobbyist name match") + "</a>";
    if (f[2]) h += ' <a class="lb org" href="' + (f[2].charAt(0) === "c" ? Site.lobbyHref("c", f[2].slice(1)) : Site.lobbyHref("e", f[2])) + '" title="The firm or organization named is in the lobbying registrations">' +
      (f[2].charAt(0) === "c" ? "Lobbying client" : "Lobbying entity") + "</a>";
    return h;
  };

  /* ---------- lobbying registrations (Illinois Secretary of State, via data.illinois.gov) ---------- */
  /* the Lobbyists page's list of entities ("e"), in-house lobbyists ("l") or clients ("c") */
  Site.lobbyList = function (k) { return Site.tryJson("data/lobby/list-" + k + ".json", null); };
  /* one entity, lobbyist, client or outside lobbyist ("o"): {r: record, n: names} */
  Site.lobbyRec = async function (t, id) { var j = await Site.tryJson("data/lobby/d/" + t + (parseInt(id, 10) % 32) + ".json", {}); return {r: j[id] || null, n: j._n || {}}; };
  Site.yearSpan = function (ys) {   /* ["2022","2023","2024","2026"] -> "2022–2024, 2026" */
    ys = ys.map(Number).sort(function (a, b) { return a - b; });
    var out = [], i = 0;
    while (i < ys.length) { var j = i; while (ys[j + 1] === ys[j] + 1) j++; out.push(i === j ? ys[i] : ys[i] + "–" + ys[j]); i = j + 1; }
    return out.join(", ");
  };
  Site.title = function (s) {   /* the state's files are in capitals: "ILLINOIS CORN GROWERS" -> "Illinois Corn Growers" */
    s = String(s || "");
    if (s !== s.toUpperCase()) return s;
    var small = {of: 1, and: 1, the: 1, for: 1, in: 1, on: 1, at: 1, to: 1, a: 1, an: 1, or: 1, by: 1, de: 1};
    var keep = /^(LLC|LLP|LP|PC|PLLC|INC|II|III|IV|USA|US|NA|AFL|CIO|AFSCME|SEIU|IBEW|UAW|IEA|CTU|AARP|PAC|CEO|IL|DBA|RE|PPG|NFIB|ACLU|AT&T|CVS|BNSF|ICC|IDOT|DCFS|CMS|PSEG|ABC|NBC|CBS)$/;
    return s.toLowerCase().split(/(\s+|-|\/|\()/).map(function (w, i) {
      var up = w.toUpperCase();
      if (keep.test(up.replace(/[.,]/g, ""))) return up;
      if (i > 0 && small[w]) return w;
      return w.replace(/^([a-z])/, function (c) { return c.toUpperCase(); }).replace(/^(mc)([a-z])/, function (m, a, b) { return "Mc" + b.toUpperCase(); }).replace(/^o'([a-z])/, function (m, c) { return "O'" + c.toUpperCase(); });
    }).join("");
  };
  Site.personName = function (s) {   /* "KARMIN, AARON J" -> "Aaron J Karmin" */
    var t = Site.title(s), m = t.match(/^([^,]+),\s*(.+)$/);
    return m ? m[2] + " " + m[1] : t;
  };
  Site.lobbyHref = function (t, id) { return "lobby.html?t=" + t + "&id=" + encodeURIComponent(id); };

  /* ---------- tally graphics (same look as Open Congress) ---------- */
  Site.tallyHTML = function (c, noPills) {
    var N = function (x) { x = Number(x); return isFinite(x) ? x : 0; };
    var yes = c.yes != null ? N(c.yes) : N(c.dY) + N(c.rY) + N(c.iY);
    var no = c.no != null ? N(c.no) : N(c.dN) + N(c.rN) + N(c.iN);
    var tot = yes + no, segs;
    if ("dY" in c) segs = ["dY", "rY", "iY", "dN", "rN", "iN"].map(function (k) { return [N(c[k]), Site.HEX[k]]; });
    else segs = [[yes, "#1e8e4e"], [no, "#c62828"]];
    var other = Math.max(0, yes - (N(c.dY) + N(c.rY) + N(c.iY)));
    if ("dY" in c && other) segs.splice(3, 0, [other, "#8a8a8a"]);
    var yp = tot ? (100 * yes / tot).toFixed(1) : "0.0", np = tot ? (100 - parseFloat(yp)).toFixed(1) : "0.0";
    var h = '<div class="tw">' + (noPills ? "" : '<div class="pills"><span class="pill y">YES ' + yes + '</span><span class="pill n">NO ' + no + "</span></div>");
    if (tot) h += '<div class="brk">' + (yes ? '<div style="flex:' + yes + '"><span class="cy">' + yp + "%</span></div>" : "") +
      (no ? '<div style="flex:' + no + '"><span class="cn">' + np + "%</span></div>" : "") + "</div>";
    h += '<div class="tbar">' + segs.map(function (s) { return s[0] ? '<i style="width:' + (s[0] / (tot || 1) * 100) + '%;background:' + s[1] + '"></i>' : ""; }).join("") + "</div></div>";
    return h;
  };
  Site.partyTable = function (c, passed) {
    var rows = [["Democratic", "d"], ["Republican", "r"]];
    if ((c.iY || 0) + (c.iN || 0) + (c.iP || 0) + (c.iNV || 0) + (c.iE || 0)) rows.push(["Independent", "i"]);
    /* Excused gets a column only when someone was excused */
    var K = ["Y", "N", "P", "NV"], name = {Y: "Yes", N: "No", P: "Present", NV: "Not voting", E: "Excused"};
    if ((c.dE || 0) + (c.rE || 0) + (c.iE || 0)) K.push("E");
    var tot = {Y: 0, N: 0, P: 0, NV: 0, E: 0};
    var mark = function (k) { return passed === true && k === "Y" ? ' <span class="ck">&#10003;</span>' : passed === false && k === "N" ? ' <span class="xx">&#10007;</span>' : ""; };
    var h = '<table class="pt"><thead><tr><th></th>' + K.map(function (k) { return "<th>" + name[k] + "</th>"; }).join("") + "</tr></thead><tbody>";
    rows.forEach(function (r) {
      h += "<tr><th>" + r[0] + "</th>" + K.map(function (k) { var n = c[r[1] + k] || 0; tot[k] += n; return "<td>" + n + "</td>"; }).join("") + "</tr>";
    });
    h += '<tr class="tt"><th>Total</th>' + K.map(function (k) { return "<td>" + tot[k] + mark(k) + "</td>"; }).join("") + "</tr></tbody></table>";
    return h;
  };
  Site.voteRow = function (ga, v, ch) {
    var rp = Site.resultPill(v.r);
    return '<a class="row vr" href="' + Site.voteHref(ga, v.id) + '"><div class="vl"><div class="t"><b>' + Site.esc(Site.billLabel(v.b)) + "</b> — " + Site.esc(v.m || "") +
      (rp ? ' <span class="pill ' + rp.c + '" style="font-size:11px;padding:1px 8px">' + rp.text + "</span>" : "") + "</div>" +
      '<div class="tt">' + Site.esc(Site.clip(v.t, 150)) + "</div>" +
      '<div class="m">' + (ch ? Site.chamberName(ch) + " · " : "") + Site.fmtDate(v.date) + '</div><div class="c"><span class="y">Yes ' + v.yes + '</span><span class="n">No ' + v.no + "</span>" +
      (v.p ? '<span class="cg">Present ' + v.p + "</span>" : "") + (v.nv ? '<span class="cg">Not voting ' + v.nv + "</span>" : "") + (v.ex ? '<span class="cg">Excused ' + v.ex + "</span>" : "") + "</div></div>" +
      '<div class="vr-b"><div class="bs">' + Site.tallyHTML(v, true) + "</div></div></a>";
  };

  /* ---------- pager (Open Congress style) ---------- */
  Site.pager = function (els, o) {
    var pages = Math.max(1, Math.ceil(o.total / o.size)), seen = {}, nums = [];
    function add(p) { if (p >= 1 && p <= pages && !seen[p]) { seen[p] = 1; nums.push(p); } }
    add(1); for (var p = o.lo - 2; p <= o.hi + 2; p++) add(p); add(pages);
    nums.sort(function (a, b) { return a - b; });
    var from = o.total ? (o.lo - 1) * o.size + 1 : 0, to = Math.min(o.total, o.hi * o.size);
    var h = '<span class="pi">' + (o.total ? "Showing " + from.toLocaleString() + "–" + to.toLocaleString() + " of " + o.total.toLocaleString() : "Nothing to show") + "</span>";
    if (pages > 1) {
      h += '<span class="pn"><button data-p="' + (o.lo - 1) + '"' + (o.lo <= 1 ? " disabled" : "") + ">‹ Prev</button>";
      var prev = 0;
      nums.forEach(function (p) {
        if (p - prev > 1) h += '<span class="pe">…</span>';
        h += '<button data-p="' + p + '"' + (p >= o.lo && p <= o.hi ? ' class="on"' : "") + ">" + p + "</button>";
        prev = p;
      });
      h += '<button data-p="' + (o.hi + 1) + '"' + (o.hi >= pages ? " disabled" : "") + ">Next ›</button></span>";
    }
    if (o.total > Math.min.apply(null, o.sizes || [25, 50, 100]))
      h += '<label class="ps">Per page <select data-s>' + (o.sizes || [25, 50, 100]).map(function (n) { return '<option value="' + n + '"' + (n === o.size ? " selected" : "") + ">" + n + "</option>"; }).join("") + "</select></label>";
    if (o.hi < pages) h += '<button class="pm" data-more="1">Show more</button>';
    els.forEach(function (el) {
      if (!el) return;
      el.className = "pager"; el.style.display = o.total ? "" : "none"; el.innerHTML = h;
      el.querySelectorAll("button[data-p]").forEach(function (b) { b.onclick = function () { o.onPage(parseInt(b.getAttribute("data-p"), 10)); }; });
      var m = el.querySelector("[data-more]"); if (m) m.onclick = function () { o.onMore(); };
      var sel = el.querySelector("select[data-s]"); if (sel) sel.onchange = function () { o.onSize(parseInt(this.value, 10)); };
    });
  };
  /* simple paged list: Site.paged(el, pagerEls, rows, renderRow, size) -> redraw function */
  Site.paged = function (listEl, pagerEls, size) {
    var st = {rows: [], lo: 1, hi: 1, size: size || 50, render: null};
    function draw() {
      var from = (st.lo - 1) * st.size, to = st.hi * st.size;
      listEl.innerHTML = st.rows.slice(from, to).map(st.render).join("") || '<p class="small">Nothing to show.</p>';
      Site.pager(pagerEls, {total: st.rows.length, size: st.size, lo: st.lo, hi: st.hi,
        onPage: function (p) { st.lo = st.hi = p; draw(); listEl.scrollIntoView({block: "start"}); },
        onMore: function () { st.hi++; draw(); },
        onSize: function (n) { st.size = n; st.lo = st.hi = 1; draw(); }});
    }
    return function (rows, render) { st.rows = rows; st.render = render || st.render; st.lo = st.hi = 1; draw(); };
  };

  /* ---------- CSV ---------- */
  function csvCell(v) { v = String(v == null ? "" : v); if (/^[=+\-@]/.test(v)) v = "'" + v; return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; }
  Site.csv = function (head, rows) { return "﻿" + [head].concat(rows).map(function (r) { return r.map(csvCell).join(","); }).join("\r\n") + "\r\n"; };
  Site.saveFile = function (name, text, type) {
    var a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], {type: (type || "text/csv") + ";charset=utf-8"}));
    a.download = name; document.body.appendChild(a); a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 500);
  };

  /* ---------- rankings and similarity ---------- */
  /* Rank 1 = most missed / most against party / highest Maverick score. Missed and against-party need at least
     25% of the chamber's largest number of votes, so members who served only briefly are not ranked. */
  Site.ranks = function (list, ch) {
    list = list.filter(function (e) { return e.s && e.ch === ch && e.s.eligible > 0; });
    var maxE = 0, maxP = 0;
    list.forEach(function (e) { maxE = Math.max(maxE, e.s.eligible); maxP = Math.max(maxP, e.s.partyVotes || 0); });
    function rank(items, val) {
      items.sort(function (a, b) { return val(b) - val(a); });
      var out = {}, r = 0;
      items.forEach(function (e, i) { if (i === 0 || val(e) !== val(items[i - 1])) r = i + 1; out[e.id] = r; });
      return {map: out, n: items.length};
    }
    return {
      missed: rank(list.filter(function (e) { return e.s.eligible >= 0.25 * maxE; }), function (e) { return e.s.missed / e.s.eligible; }),
      against: rank(list.filter(function (e) { return e.s.partyVotes > 0 && e.s.partyVotes >= 0.25 * maxP; }), function (e) { return e.s.against / e.s.partyVotes; }),
      maverick: rank(list.filter(function (e) { return e.s.partyVotes > 0; }), function (e) { return e.s.maverick || 0; })
    };
  };
  Site.rankText = function (R, kind, id) { var r = R[kind].map[id]; return r ? "#" + r + " of " + R[kind].n : "—"; };
  function sgn(c) { return "yY".indexOf(c) > -1 ? 1 : "nN".indexOf(c) > -1 ? -1 : 0; }
  Site.sgn = sgn;
  Site.agree = function (a, b) {
    var same = 0, common = 0, n = Math.min(a.length, b.length);
    for (var i = 0; i < n; i++) { var x = sgn(a[i]), y = sgn(b[i]); if (x && y) { common++; if (x === y) same++; } }
    return {same: same, common: common, pct: common ? 100 * same / common : null};
  };
  Site.castCount = function (s) { var n = 0; for (var i = 0; i < s.length; i++) if (sgn(s[i])) n++; return n; };
  Site.similar = function (rows, mine, skip) {
    var need = Math.max(5, 0.5 * Site.castCount(mine)), out = [];
    Object.keys(rows).forEach(function (o) {
      if (o === skip) return;
      var r = Site.agree(mine, rows[o]);
      if (r.common >= need) out.push({id: o, pct: r.pct, same: r.same, common: r.common});
    });
    return out;
  };

  /* ---------- cumulative line charts (Compare page) ---------- */
  Site.COLORS = ["#1d1d1b", "#2f6fb5", "#c0504d", "#5a9a3a", "#8e5ba6", "#d98c1f", "#2a9d9d", "#8a8a8a"];
  Site.cumulativeCounts = function (map, start) {
    var pts = [[0, 0]], tot = 0, last = 0;
    Object.keys(map || {}).sort().forEach(function (k) {
      var t = Date.parse(k); if (isNaN(t)) return;
      var d = Math.max(0, Math.round((t - start) / 86400000));
      tot += map[k]; last = d; pts.push([d, tot]);
    });
    return {pts: pts, total: tot, last: last};
  };
  Site.countAt = function (c, day) { var n = 0; c.pts.forEach(function (p) { if (p[0] <= day) n = p[1]; }); return n; };
  Site.lineChart = function (el, series, opt) {
    opt = opt || {};
    var W = opt.w || 460, H = opt.h || 260, L = 44, R = 14, T = 12, B = 34, DAYS = opt.days || 745;
    var ymax = 10;
    series.forEach(function (s) { ymax = Math.max(ymax, s.c.total); });
    var step = ymax <= 50 ? 10 : ymax <= 150 ? 25 : ymax <= 300 ? 50 : ymax <= 700 ? 100 : ymax <= 1500 ? 250 : ymax <= 4000 ? 500 : 1000;
    ymax = Math.ceil(ymax / step) * step;
    function X(d) { return L + d / DAYS * (W - L - R); }
    function Y(v) { return T + (1 - v / ymax) * (H - T - B); }
    var g = "";
    for (var v = 0; v <= ymax; v += step)
      g += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + Y(v) + '" y2="' + Y(v) + '" stroke="#e6e6e0"/><text x="' + (L - 6) + '" y="' + (Y(v) + 4) + '" font-size="11" fill="#6b6b66" text-anchor="end">' + v.toLocaleString() + "</text>";
    [[0, "Start"], [182, "Jul"], [365, "Jan, yr 2"], [547, "Jul"], [730, "Jan"]].forEach(function (t) {
      g += '<text x="' + X(t[0]) + '" y="' + (H - 12) + '" font-size="11" fill="#6b6b66" text-anchor="' + (t[0] === 0 ? "start" : t[0] === 730 ? "end" : "middle") + '">' + t[1] + "</text>";
    });
    series.slice().reverse().forEach(function (s) {
      var d = "", prev = 0;
      s.c.pts.forEach(function (p, i) { d += (i ? "L" : "M") + X(p[0]).toFixed(1) + " " + Y(prev).toFixed(1) + (i ? "L" + X(p[0]).toFixed(1) + " " + Y(p[1]).toFixed(1) : ""); prev = p[1]; });
      d += "L" + X(s.c.last).toFixed(1) + " " + Y(s.c.total).toFixed(1);
      g += '<path d="' + d + '" fill="none" stroke="' + s.color + '" stroke-width="' + (s.bold ? 3 : 1.8) + '" stroke-linejoin="round"' + (s.dash ? ' stroke-dasharray="6 4"' : "") + "/>" +
        '<circle cx="' + X(s.c.last).toFixed(1) + '" cy="' + Y(s.c.total).toFixed(1) + '" r="' + (s.bold ? 4 : 3) + '" fill="' + s.color + '"/>';
    });
    g += '<line class="cl" x1="0" x2="0" y1="' + T + '" y2="' + (H - B) + '" stroke="#999" stroke-dasharray="3 3" style="display:none"/>' +
      '<rect class="ov" x="' + L + '" y="' + T + '" width="' + (W - L - R) + '" height="' + (H - T - B) + '" fill="transparent"/>';
    el.innerHTML = '<svg viewBox="0 0 ' + W + " " + H + '" width="100%" role="img" aria-label="' + Site.esc(opt.label || "Chart") + '">' + g + '</svg><div class="ctip" style="display:none"></div>';
    var svg = el.querySelector("svg"), line = svg.querySelector(".cl"), tip = el.querySelector(".ctip");
    function move(e) {
      var r = svg.getBoundingClientRect(), px = (e.clientX - r.left) / r.width * W;
      var day = Math.max(0, Math.min(DAYS - 1, Math.round((px - L) / (W - L - R) * DAYS)));
      line.setAttribute("x1", X(day)); line.setAttribute("x2", X(day)); line.style.display = "";
      tip.innerHTML = "<b>Day " + day + "</b> <span>(about month " + (Math.floor(day / 30.4) + 1) + ")</span>" + series.map(function (s) {
        var past = day > s.c.last + 20 && s.live;
        return '<div><i style="background:' + s.color + '"></i>' + Site.esc(s.label) + ": <b>" + (past ? "—" : Site.countAt(s.c, day).toLocaleString()) + "</b></div>";
      }).join("");
      tip.style.display = "block";
      var left = (e.clientX - r.left) + 12;
      if (left + tip.offsetWidth > r.width) left = e.clientX - r.left - tip.offsetWidth - 12;
      tip.style.left = Math.max(0, left) + "px"; tip.style.top = Math.max(0, e.clientY - r.top - 20) + "px";
    }
    var ov = svg.querySelector(".ov");
    ov.addEventListener("mousemove", move);
    ov.addEventListener("mouseleave", function () { line.style.display = "none"; tip.style.display = "none"; });
    ov.addEventListener("touchmove", function (e) { if (e.touches[0]) move(e.touches[0]); }, {passive: true});
  };

  /* ---------- Rep. You: the visitor's own picks, kept only in this browser ---------- */
  var YK = "oil-you-v1";
  function yload() { try { var d = JSON.parse(localStorage.getItem(YK) || "null"); if (d && d.v) return d; } catch (e) {} return {on: false, v: {}}; }
  function ysave(d) { try { localStorage.setItem(YK, JSON.stringify(d)); return true; } catch (e) { return false; } }
  Site.you = {
    on: function () { return !!yload().on; },
    setOn: function (b) { var d = yload(); d.on = !!b; ysave(d); },
    key: function (ga, ch, id) { return ga + "|" + ch + "|" + id; },
    get: function (ga, ch, id) { return yload().v[Site.you.key(ga, ch, id)] || 0; },
    set: function (ga, ch, id, val) { var d = yload(), k = Site.you.key(ga, ch, id); if (val) d.v[k] = val; else delete d.v[k]; ysave(d); },
    count: function (ga, ch) { var n = 0, p = ga + "|" + ch + "|", v = yload().v; Object.keys(v).forEach(function (k) { if (k.indexOf(p) === 0) n++; }); return n; },
    clear: function () { var d = yload(); d.v = {}; ysave(d); },
    /* the picks as a matrix row: y / n / - for each vote, in matrix order */
    vec: function (mx, ga, ch) { var v = yload().v; return mx.votes.map(function (id) { var x = v[Site.you.key(ga, ch, id)]; return x > 0 ? "y" : x < 0 ? "n" : "-"; }).join(""); },
    csv: function () {
      var v = yload().v, rows = [["General Assembly", "Chamber", "Vote ID", "Vote"]];
      Object.keys(v).sort().forEach(function (k) { var p = k.split("|"); rows.push([p[0], p[1], p[2], v[k] > 0 ? "Yes" : "No"]); });
      return "﻿" + rows.map(function (r) { return r.join(","); }).join("\r\n") + "\r\n";
    },
    /* After a General Assembly's votes move to ilga.gov, picks saved under Open States vote ids are moved to the
       ilga.gov id of the same roll call (data/ga/104/vote_idmap.json; only the 104th ever used the old ids). */
    migrate: async function () {
      var d = yload(), old = Object.keys(d.v).filter(function (k) { var p = k.split("|"); return p[0] === "104" && !/^\d{3}00[A-Z]/.test(p[2]); });
      if (!old.length) return;
      var map = await Site.json("data/ga/104/vote_idmap.json");
      d = yload();
      old.forEach(function (k) {
        var p = k.split("|");
        if (map[p[2]] && d.v[k]) { var nk = Site.you.key(p[0], p[1], map[p[2]]); if (!d.v[nk]) d.v[nk] = d.v[k]; delete d.v[k]; }
      });
      ysave(d);
    },
    importCsv: function (text) {
      var d = yload(), added = 0, skipped = 0;
      String(text).replace(/^﻿/, "").split(/\r?\n/).forEach(function (line, i) {
        var c = line.split(",").map(function (x) { return x.trim().replace(/^"|"$/g, ""); });
        if (c.length < 4 || (i === 0 && isNaN(parseInt(c[0], 10)))) return;
        var ch = c[1].toLowerCase(), val = c[3].toLowerCase();
        var yv = /^(yes|y|yea|1)$/.test(val) ? 1 : /^(no|n|nay|-1)$/.test(val) ? -1 : 0;
        if (!parseInt(c[0], 10) || (ch !== "house" && ch !== "senate") || !c[2] || !yv) { skipped++; return; }
        d.v[Site.you.key(parseInt(c[0], 10), ch, c[2])] = yv; added++;
      });
      d.on = true; ysave(d); return {added: added, skipped: skipped};
    }
  };

  /* ---------- footer and top navigation ---------- */
  Site.footer = function () {
    if (document.getElementById("sitefoot")) return;
    var f = document.createElement("footer");
    f.id = "sitefoot"; f.className = "sitefoot";
    f.innerHTML = '<div><a href="data.html">Data and sources</a> · <a href="' + Site.REPO + '" target="_blank" rel="noopener">Source code on GitHub</a></div>' +
      '<div>Bills and votes from the <a href="https://www.ilga.gov" target="_blank" rel="noopener">Illinois General Assembly</a> website; legislators from ' +
      '<a href="https://github.com/openstates/people" target="_blank" rel="noopener">Open States</a> (Plural Policy). Check important details against ilga.gov.</div>' +
      '<div id="lastup">Last updated: checking…</div>';
    document.body.appendChild(f);
    Site.assemblies().then(function (a) {
      var d = new Date(a.updated);
      document.getElementById("lastup").textContent = a.updated ? "Data last updated: " + (isNaN(d) ? a.updated : d.toLocaleString([], {dateStyle: "medium", timeStyle: "short"})) : "";
    });
  };
  Site.nav = async function (active) {
    var host = document.getElementById("nav");
    if (!host) return;
    Site.footer();
    Site.you.migrate().catch(function () {});
    var a = await Site.assemblies(), on = await Site.pickGA(), keep = Site.qs().get("ga") && on.ga !== a.latest ? "?ga=" + on.ga : "";   /* stay in the General Assembly being looked at */
    function menu(page, label) {
      var cur = a.assemblies.filter(function (x) { return x.ga === a.latest; })[0] || a.assemblies[0];
      var h = '<div class="menu"><div class="mh">' + Site.gaName(cur.ga) + (cur.state === "current" ? " (current)" : "") + "</div>";
      ["house", "senate"].forEach(function (ch) { h += '<a href="' + page + "?chamber=" + ch + "&ga=" + cur.ga + '">' + Site.chamberName(ch) + " " + label + "</a>"; });
      if (page === "members.html") {
        h += '<div class="mh">Voting relationships</div>';
        ["house", "senate"].forEach(function (ch) { h += '<a href="relationships.html?chamber=' + ch + "&ga=" + cur.ga + '">' + Site.chamberName(ch) + " voting map</a>"; });
      }
      var prev = a.assemblies.filter(function (x) { return x.ga !== cur.ga; });
      if (page === "votes.html") prev = prev.filter(function (x) { return x.state !== "next"; });
      if (prev.length) {
        h += '<div class="mh">Other General Assemblies</div>';
        prev.forEach(function (x) {
          h += '<div class="mrow"><span>' + Site.ordinal(x.ga) + " (" + x.years + ")</span>" +
            ["house", "senate"].map(function (ch) { return '<a href="' + page + "?chamber=" + ch + "&ga=" + x.ga + '">' + Site.chamberName(ch) + "</a>"; }).join("") + "</div>";
        });
      }
      return h + "</div>";
    }
    function dd(name, text, page, label) {
      return '<div class="tab dd' + (active === name ? " on" : "") + '"><button type="button" aria-haspopup="true" aria-expanded="false">' + text + " ▾</button>" + menu(page, label) + "</div>";
    }
    function tab(name, text, href) { return '<div class="tab' + (active === name ? " on" : "") + '"><button type="button" data-href="' + href + '">' + text + "</button></div>"; }
    host.innerHTML = '<nav class="topnav"><a class="brand" href="index.html">' + Site.NAME + "</a>" +
      dd("votes", "Votes", "votes.html", "votes") + dd("members", "Members", "members.html", "members") +
      tab("bills", "Bills", "bills.html" + keep) + tab("hearings", "Hearings", "hearings.html" + keep) + tab("lobby", "Lobbyists", "lobbyists.html" + keep) + tab("compare", "Compare", "compare.html") + tab("data", "Data", "data.html") + tab("you", "Rep. You", "you.html" + keep) + "</nav>";
    host.querySelectorAll("[data-href]").forEach(function (b) { b.addEventListener("click", function () { location.href = b.dataset.href; }); });
    var tabs = host.querySelectorAll(".tab.dd");
    function closeAll() { tabs.forEach(function (t) { t.classList.remove("open"); t.firstChild.setAttribute("aria-expanded", "false"); }); }
    tabs.forEach(function (t) {
      t.firstChild.addEventListener("click", function (e) {
        e.stopPropagation();
        var was = t.classList.contains("open");
        closeAll();
        if (!was) { t.classList.add("open"); t.firstChild.setAttribute("aria-expanded", "true"); }
      });
    });
    document.addEventListener("click", closeAll);
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") closeAll(); });
  };

  window.Site = Site;
})();

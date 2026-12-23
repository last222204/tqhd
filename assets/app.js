/* 화면 그리기만 한다. 판정은 core.js (TQHD), 문구는 ui.js (TQHD_UI).
 * 순서: ① 가격 → ② 지금 상태 → ③ 기준선 → ④ 흐름 → ⑤ 휴장 갭 → ⑥ 각오 (TQQQ 는 언제나 QQQ 보다 먼저) */
(function () {
  "use strict";
  var T = window.TQHD, U = window.TQHD_UI, cfg = window.TQHD_CONFIG || {};
  var POLL_MS = 30 * 1000, STATE_MS = 10 * 60 * 1000, FETCH_TIMEOUT = 10 * 1000;

  // localhost 에서만: ?now=ISO 로 시계 바꾸기, ?quotes=URL 로 가짜 시세
  var local = /^(localhost|127\.0\.0\.1)$/.test(location.hostname);
  var qs = new URLSearchParams(location.search);
  var fakeNow = local && qs.get("now") ? Date.parse(qs.get("now")) : null;
  var t0 = Date.now();
  function now() { return fakeNow != null ? fakeNow + (Date.now() - t0) : Date.now(); }
  var proxyUrl = local ? (qs.get("quotes") || "/quotes") : (cfg.proxyUrl || "");
  var stateUrl = local && qs.get("state") ? qs.get("state") : "data/state.json";   // localhost 시험용 state 바꾸기

  var rawState = null, state = null, quotes = null, lastTry = null, lastOk = null, stateErr = null, chartData = null;
  var status = null;                                       // data/status.json (자동 갱신 성공·실패, r51)
  var $ = function (id) { return document.getElementById(id); };

  // 기준선 % 기준 (장중에만 고를 수 있음): "ref" = 현재가 대비, "prev" = 전일 종가 대비
  var BASIS_KEY = "tqhd.basis";
  var basis = (function () { try { return localStorage.getItem(BASIS_KEY) === "prev" ? "prev" : "ref"; } catch (e) { return "ref"; } })();
  function setBasis(b) { basis = b; try { localStorage.setItem(BASIS_KEY, b); } catch (e) { /* 저장 못 해도 화면은 그대로 */ } }

  // ── 아이콘 (인라인 SVG 다섯 개) ───────────
  function svg(d) { return '<svg class="ico" viewBox="0 0 16 16" aria-hidden="true">' + d + "</svg>"; }
  var ICON = {
    fx: svg('<path d="M2.5 5.5h10l-2.5-2.5"/><path d="M13.5 10.5h-10l2.5 2.5"/>'),
    fut: svg('<path d="M2 12.5l3.5-3.5 3 2L14 4.5"/><path d="M10.5 4.5H14V8"/>'),
    ma: svg('<path d="M2 6h12"/><path d="M2 10.5h12"/>'),
    rsi: svg('<path d="M3 13V9.5"/><path d="M6.3 13V5"/><path d="M9.7 13V7.5"/><path d="M13 13V3"/>'),
    clock: svg('<circle cx="8" cy="8" r="6"/><path d="M8 4.8V8l2.3 1.4"/>')
  };

  // ── 숫자 표기 ─────────────────────────────
  function N(s) { return '<span class="num">' + s + "</span>"; }
  function usd(x, d) { return x == null || !isFinite(x) ? "–" : "$" + x.toLocaleString("en-US", { minimumFractionDigits: d == null ? 2 : d, maximumFractionDigits: d == null ? 2 : d }); }
  function num(x, d) { return x == null || !isFinite(x) ? "–" : x.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }); }
  function pct(x) { if (x == null || !isFinite(x)) return "–"; var v = x * 100; return (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(2) + "%"; }
  function arrowPct(x) { return (x > 0 ? "↑ " : x < 0 ? "↓ " : "") + pct(x); }
  function cls(x) { return x > 0 ? "up" : x < 0 ? "down" : ""; }
  var WD = ["일", "월", "화", "수", "목", "금", "토"];
  function kstDay(t) { var d = new Date(t + 9 * 3600e3); return (d.getUTCMonth() + 1) + "/" + d.getUTCDate() + "(" + WD[d.getUTCDay()] + ")"; }
  function kstHM(t) { return T.fmtKst(t, false); }
  function when(t) { if (t == null) return "–"; return kstDay(t) === kstDay(now()) ? kstHM(t) : T.fmtKst(t); }
  function left(ms) { var m = Math.max(0, Math.round(ms / 60000)); return (m >= 60 ? Math.floor(m / 60) + "시간 " : "") + (m % 60) + "분"; }
  function md(iso) { return iso.slice(5).replace("-", "/"); }
  function isEarly(s) { return s && Date.parse(s.close_utc) - Date.parse(s.open_utc) < 6.5 * 3600e3 - 1; }
  function em(s) { return U.EMOJI[s] || ""; }
  function isLive(v) { return v.mode === "live" || v.mode === "closed"; }

  // ── 마스코트 (상태 배너에만, 한 장만 받는다) ──
  var mascotState = null, mascotFailed = {};
  (function () {
    var img = $("mascotImg");
    img.addEventListener("load", function () { if (mascotState) $("mascot").hidden = false; });
    img.addEventListener("error", function () { if (mascotState) mascotFailed[mascotState] = true; $("mascot").hidden = true; });
  })();
  function mascot(s) {
    var pic = $("mascot");
    if (!s || mascotFailed[s]) { pic.hidden = true; mascotState = s; return; }
    if (s === mascotState) return;
    mascotState = s;
    var pic2 = s === "shade" ? "day" : s;                  // ⛱️ 그늘 전용 그림은 없음 → 낮 그림
    $("mascotWebp").srcset = "assets/mascot-" + pic2 + ".webp";
    $("mascotImg").src = "assets/mascot-" + pic2 + ".png";
  }

  // ── ① 가격 (TQQQ 왼쪽, QQQ 오른쪽) · 보기용: 판정과 무관 ──
  // 값 고르기는 core 의 T.bestPrices (정규장 → 프리·애프터 → 선물 추정 → 확정 종가, 종목마다 따로)
  var KIND = { regular: "실시간", pre: "프리장", post: "애프터장", futures: "선물 추정" };
  function kindTag(p) {
    if (p.kind === "close") return '<span class="tag off">확정 종가 · ' + md(p.baseDate) + "</span>";
    return '<span class="tag">' + KIND[p.kind] + "</span>" + '<span class="t num">' + when(p.t) + "</span>";
  }
  function sameKind(a, b) { return a.kind === b.kind && (a.kind !== "close" || a.baseDate === b.baseDate); }
  function priceCell(sym, p, ownTag) {
    var ext = p.kind === "pre" || p.kind === "post" || p.kind === "futures";
    return '<div class="pcell" data-sym="' + sym + '"><div class="k">' + sym + (p.via ? ' <span class="tag est">추정</span>' : "") +
      (ownTag ? '<span class="ptag">' + kindTag(p) + "</span>" : "") + "</div>" +
      '<div class="num num-big' + (p.est ? " dim" : "") + '">' + (p.est ? "≈" : "") + usd(p.price) + "</div>" +
      '<div class="pchg num ' + cls(p.chg) + '">' + (p.chg == null ? "전일 대비 –" : pct(p.chg)) + "</div>" +
      (ext ? '<div class="pbase num">정규장 종가 ' + usd(p.base) + " · " + md(p.baseDate) + "</div>" : "") + "</div>";
  }
  function prices() {
    var b = T.bestPrices(state, quotes, now()), t = b.tqqq, q = b.qqq, h = "";
    if (!t || !q) { $("prices").innerHTML = '<div class="off-msg">가격 없음</div>'; return; }
    var shared = sameKind(t, q);
    if (shared) {
      var tt = t.kind === "close" ? t : (t.t >= q.t ? t : q);       // 같은 종류면 둘 중 늦은 시각
      h += '<div class="ch">' + kindTag({ kind: t.kind, t: tt.t, baseDate: t.baseDate }) + "</div>";
    }
    h += '<div class="pc">' + priceCell("TQQQ", t, !shared) + priceCell("QQQ", q, !shared) + "</div>";
    $("prices").innerHTML = h;
    window.__prices = b;
  }

  // ── ② 지금 상태 ───────────────────────────
  function confLine(v) {
    var c = v.confirmed;
    return '<div class="conf">어제 종가 <span class="v">' + em(c.state) + " " + U.word(c.state, c.weight) + "</span> · 확정 " +
      N(md(c.date) + " " + usd(c.close)) + "</div>";
  }
  function badgeHtml(b) { return b ? '<span class="badge"><span class="em">' + b.emoji + "</span>" + b.text + "</span>" : ""; }
  function bigState(s, w) {
    return '<div class="state"><span class="em">' + em(s) + '</span><span class="w">' + U.word(s, w).replace(/ (\d+%)$/, "") +
      "</span>" + '<span class="wt num">' + (s === "night" ? "현금" : "TQQQ " + U.weightOf(s, w) + "%") + "</span></div>";
  }
  function nextOpen(s) {
    if (!s) return "";
    return '<div class="meta">' + ICON.clock + "다음 개장 " + N(kstDay(Date.parse(s.open_utc)) + " " + kstHM(Date.parse(s.open_utc))) +
      (isEarly(s) ? " · 조기 폐장 " + N(kstHM(Date.parse(s.close_utc))) + " 마감" : "") + "</div>";
  }

  function banner(v) {
    var el = $("banner"), h = "", st = null, c = v.confirmed;
    if (isLive(v)) {
      var L = v.live, close = Date.parse(v.session.close_utc);
      var timeLeft = L && L.closing ? "장 마감" : "마감 " + kstHM(close) + "까지 " + left(close - now());
      var early = isEarly(v.session) ? badgeHtml({ emoji: "⏱️", text: "조기 폐장" }) : "";
      if (L && L.ok) {
        st = L.eval.state;
        h += '<div class="lbl">' + (L.closing ? "오늘 종가" : "지금") + early + "</div>" + bigState(L.eval.state, L.eval.weight);
        h += confLine(v);
        if (L.differs) h += '<div class="diff">종가에 ' + U.word(c.state, c.weight) + " → " + U.word(L.eval.state, L.eval.weight) + "</div>";
      } else {
        h += "<div>" + badgeHtml(U.badge(v)) + early + "</div>";
        h += '<div class="state"><span class="w off">실시간 판정 없음</span></div>';
        h += '<div class="off-msg">' + (L ? L.text : "실시간 연결 끊김, 전일 종가 기준만 유효") + "</div>";
        h += confLine(v);
      }
      h += '<div class="meta">' + ICON.clock + N(timeLeft) + "</div>";
    } else if (v.mode === "gap") {
      st = c.state;
      h += '<div class="lbl">확정 상태' + badgeHtml(U.badge(v)) + "</div>" + bigState(c.state, c.weight);
      h += '<div class="conf">' + N("확정 " + md(c.date) + " 종가 · RSI2 " + num(c.rsi2, 1)) + "</div>";
      h += nextOpen(v.next);
      var g = v.gap;
      if (g && g.ok && g.differs) {
        h += '<div class="diff">선물대로 열리면 ' + U.word(c.state, c.weight) + " → " + U.word(g.eval.state, g.eval.weight) + " (맨 아래 휴장 갭)</div>";
      }
    } else {
      h += badgeHtml(U.badge(v));
      h += '<div class="state"><span class="w off">지금 상태 계산 안 함</span></div>';
      h += confLine(v);
    }
    el.className = "banner" + (st ? " s-" + st : "");
    $("bannerBody").innerHTML = h;
    mascot(st || (c && c.state));                          // 지금 상태가 없으면 어제 확정 상태
  }

  function todo(v) {
    var t = U.todayLine(v);
    var label = v.mode === "closed" && v.live && v.live.ok ? "오늘 종가 기준" : "오늘 할 일";
    $("todo").innerHTML = '<span class="lbl">' + label + '</span><span class="cmd ' + t.kind + '">' + t.text + "</span>";
  }

  function freshBar(v) {
    var f = U.freshLine(v), el = $("fresh");
    el.hidden = !f;
    el.className = "fresh" + (f ? " " + f.kind : "");
    el.innerHTML = f ? "<b>" + (f.kind === "stop" ? "⚠️ " : "") + f.text + "</b>" + (f.sub ? "<span>" + f.sub + "</span>" : "") : "";
  }

  function alerts(v) {
    $("alerts").innerHTML = v.warnings.map(function (w) { return '<div class="alert">' + w + "</div>"; }).join("");
  }

  // ── ③ 기준선 ──────────────────────────────
  // 휴장 때 선물 '예상 시가'는 쓰지 않는다: 장중엔 실제 가격(v.card), 그 외엔 확정 종가 기준(T.card(state, null)).
  var NAME = {
    sma50: ["☀️ 50일선", null], sma200: ["☀️ 200일선", null],
    hunt: ["🏹 전액 매수", ""], hunt_exit: ["🌙 전부 매도", "RSI2 50 위"],
    shade: ["⛱️ 절반 매도", "낮 + 200일선 × 1.2 초과"]
  };
  // 🏹 줄은 하나: 지금 크로스 상태에 맞는 경계만(r50)
  function nameOf(key, c) {
    if (key === "hunt") return [NAME.hunt[0], c.hunting ? "사냥 중 · RSI2 50까지 유지" : c.huntStart.golden ? "골든크로스 · RSI2 15 아래" : "데드크로스 · RSI2 5 아래"];
    return NAME[key];
  }
  function pc(p, d) { return '<div class="c"><div class="num">' + usd(p) + '</div><div class="num ' + cls(d) + '">' + arrowPct(d) + "</div></div>"; }
  function pline(sym, p, d) {
    return '<div class="pl"><span class="s">' + sym + '</span><span class="num">' + usd(p) + '</span><span class="num ' + cls(d) + '">' + pct(d) + "</span></div>";
  }

  function seg(attr, items, cur) {
    return '<span class="seg">' + items.map(function (x) {
      return '<button type="button" data-' + attr + '="' + x[0] + '"' + (x[0] === cur ? ' class="on"' : "") + ">" + x[1] + "</button>";
    }).join("") + "</span>";
  }

  function card(v) {
    var c = isLive(v) ? v.card : (v.mode === "gap" ? T.card(state, null) : null);
    if (!c) {
      $("cardHead").innerHTML = '<div class="prev">기준 데이터가 멈춰 계산하지 않습니다</div>';
      $("chartBox").hidden = true; $("chartNote").hidden = true; $("cardBoxes").innerHTML = ""; $("numsBody").innerHTML = "";
      return;
    }
    var ref = c.ref, useRef = !!ref && basis === "ref";
    var qBase = useRef ? ref.price : c.prev;
    var tBase = useRef ? (v.tqqq ? v.tqqq.price : T.tqqqAt(state, ref.price)) : state.tqqq_prev_close;
    var h = "";

    // 1) 머리: 태그 + 현재가/전일 토글, 아래 줄에 QQQ/TQQQ 보기 + 기간
    var tag = !ref ? '<span class="tag off">전일 종가</span>' : ref.kind === "now" ? '<span class="tag">실시간</span>' : '<span class="tag">오늘 종가</span>';
    var sw = ref ? seg("basis", [["ref", "현재가 대비"], ["prev", "전일 종가 대비"]], useRef ? "ref" : "prev")
                 : '<span class="basis-txt">전일 종가 대비</span>';
    var ch = window.TQHD_CHART, chartOn = ch && !ch.failed() && chartData;
    var hs = c.huntStart, qd = state.qqq_div;   // r48: 오늘 QQQ 배당락이면 한 줄(기준선 × (1 − D/C) 반영), 아니면 아무것도 없음
    $("cardHead").innerHTML = '<div class="ch">' + tag + sw + "</div>" +
      '<div class="divnote">🏹 사냥 시작: ' + (hs.golden ? "골든크로스 → RSI2 15 미만" : "데드크로스 → RSI2 5 미만") + " · 골든크로스 경계 " + usd(c.goldenEdge) + "</div>" +
      (qd && qd.amount > 0 ? '<div class="divnote">오늘 QQQ 배당락' + (qd.presumed ? "(추정)" : "") + " −$" + qd.amount.toFixed(2) + " · 기준선에 반영</div>" : "") +
      (chartOn ? '<div class="ch ch2">' + seg("view", [["qqq", "QQQ 보기"], ["tqqq", "TQQQ 보기"]], ch.view()) +
                 seg("range", [["3m", "3개월"], ["6m", "6개월"], ["1y", "1년"]], ch.range()) + "</div>" : "");

    // 2) 차트
    if (chartOn) {
      $("chartBox").hidden = false;
      ch.update(chartCtx(v, c, qBase, tBase));
    } else {
      $("chartBox").hidden = true; $("chartNote").hidden = true;
    }

    // 상태가 바뀌는 가장 가까운 가격
    function box(x, arrow, word) {
      var head = '<div class="k">' + arrow + " " + word + "</div>";
      if (!x) return '<div class="cb">' + head + '<div class="none">안 바뀜</div></div>';
      var tq = T.tqqqAt(state, x.price);
      return '<div class="cb">' + head + '<div class="to">' + em(x.state) + " " + U.word(x.state, x.weight) + "</div>" +
        pline("TQQQ", tq, tq / tBase - 1) + pline("QQQ", x.price, x.price / qBase - 1) + "</div>";
    }
    $("cardBoxes").innerHTML = '<div class="chg">' + box(c.changes.down, "↓", "내려가면") + box(c.changes.up, "↑", "올라가면") + "</div>";

    // 4) 숫자로 보기 (접힘): 게이지 + 표 + RSI2
    h += '<div class="gcap">QQQ 가 선보다 몇 % 위/아래</div>';
    h += gauges(c, ref ? ref.price : c.prev, ref ? c.rsi2 : v.confirmed.rsi2);

    // 표: [이름 | TQQQ | QQQ]
    var by = {};
    c.rows.forEach(function (r) { by[r.key] = r; });
    function row(key) {
      var r = by[key], nm = nameOf(key, c);
      var sub = nm[1] || ("선 " + num(r.line, 2));
      return '<div class="tr"><div class="n"><span>' + nm[0] + "</span><small>" + sub + "</small></div>" +
        pc(r.tqqq, r.tqqq / tBase - 1) + pc(r.price, r.price / qBase - 1) + "</div>";
    }
    h += '<div class="tb"><div class="th"><span></span><span>TQQQ</span><span>QQQ</span></div>';
    h += '<div class="grp">그늘선 <small>낮인데 이 위로 마감하면 TQQQ 50%</small></div>' + row("shade");
    h += '<div class="grp">낮 경계선 <small>하나라도 위면 낮</small></div>' + row("sma50") + row("sma200");
    h += '<div class="grp">사냥선 <small>밤(둘 다 아래)일 때만 씀</small></div>' + row("hunt") + row("hunt_exit");
    h += "</div>";

    h += '<div class="rsi"><span class="n">' + ICON.rsi + 'RSI2</span><span class="v num">' + num(ref ? c.rsi2 : v.confirmed.rsi2, 1) +
         "<small>" + (ref ? (ref.kind === "close" ? "오늘 종가" : "지금") : "확정") + "</small></span></div>";
    $("numsBody").innerHTML = h;
  }

  // 차트에 넘길 값 (그리기만 chart.js 가 한다)
  var SHORT = { shade: "⛱️그늘", sma50: "☀️50일", sma200: "☀️200일", hunt: "🏹사냥", hunt_exit: "🌙청산" };
  function chartCtx(v, c, qBase, tBase) {
    var live = null, gap = null, L = v.live;
    if (isLive(v) && L && L.ok) {
      live = { date: v.session.date, qqq: L.price, tqqq: v.tqqq ? v.tqqq.price : T.tqqqAt(state, L.price),
               sma50: L.eval.sma50, sma200: L.eval.sma200, rsi2: L.eval.rsi2, state: L.eval.state, weight: L.eval.weight };
    }
    if (v.mode === "gap" && v.gap && v.gap.ok && v.next) {
      gap = { date: v.next.date, qqq: v.gap.qqqOpen, tqqq: v.gap.tqqqOpen, rsi2: v.gap.eval.rsi2, state: v.gap.eval.state, weight: v.gap.eval.weight };
    }
    var lines = c.rows.map(function (r) {
      return { key: r.key, name: SHORT[r.key], qqq: r.price, tqqq: r.tqqq, qPct: r.price / qBase - 1, tPct: r.tqqq / tBase - 1 };
    });
    return { rows: chartData.rows, asOf: chartData.as_of, live: live, gap: gap, lines: lines,
             curState: live ? live.state : v.confirmed.state };
  }
  $("card").addEventListener("click", function (e) {
    var b = e.target.closest && e.target.closest("[data-basis],[data-view],[data-range]");
    if (!b) return;
    if (b.hasAttribute("data-basis")) setBasis(b.getAttribute("data-basis"));
    if (b.hasAttribute("data-view")) window.TQHD_CHART.setView(b.getAttribute("data-view"));
    if (b.hasAttribute("data-range")) window.TQHD_CHART.setRange(b.getAttribute("data-range"));
    render();
  });

  // 차트를 못 그리면(라이브러리·chart.json 실패) 차트 칸을 숨기고 숫자로 보기를 펼친다
  var chartFailedOnce = false;
  function chartFail() {
    $("chartBox").hidden = true; $("chartNote").hidden = true;
    if (!chartFailedOnce) { chartFailedOnce = true; $("nums").open = true; }
    if (state) render();
  }
  if (window.TQHD_CHART) {
    window.TQHD_CHART.init({ el: $("chartEl"), legendEl: $("chartLegend"), tipEl: $("chartTip"), noteEl: $("chartNote"), onFail: chartFail,
                             badUrl: local && qs.get("nochart") ? "/no-such/lightweight-charts.js" : null });
  } else {
    chartFail();
  }

  // 게이지 세 개
  var LINE_RANGE = 0.10;                                   // 선 ±10% 를 양 끝으로 (넘으면 끝에 붙음)
  function lineGauge(label, cross, price) {
    var d = price / cross - 1;                             // QQQ 가 선보다 몇 % 위(+)/아래(−)
    var x = Math.max(-1, Math.min(1, d / LINE_RANGE)) * 50;
    var fill = d >= 0 ? "left:50%;width:" + x + "%" : "left:" + (50 + x) + "%;width:" + (-x) + "%";
    return '<div class="g"><span class="gl">' + label + '</span><span class="gb"><i class="fill ' + (d >= 0 ? "up" : "down") +
      '" style="' + fill + '"></i><i class="mid"></i></span><span class="gv num ' + cls(d) + '">' + pct(d) + "</span></div>";
  }
  function rsiGauge(r) {
    var zones = [[0, 5], [5, 15], [15, 50], [50, 100]], h = '<span class="gb rsi">';
    zones.forEach(function (z, i) {
      var cur = r != null && (i === 3 ? r > 50 : r >= z[0] && (i === 2 ? r <= 50 : r < z[1]));
      h += '<i class="z' + (cur ? " cur" : "") + (i === 0 ? " first" : "") + (i === 3 ? " last" : "") +
           '" style="left:' + z[0] + "%;width:" + (z[1] - z[0]) + '%"></i>';
    });
    [5, 15, 50].forEach(function (t) { h += '<i class="tick" style="left:' + t + '%"></i>'; });
    if (r != null) h += '<i class="dot" style="left:' + Math.max(0, Math.min(100, r)) + '%"></i>';
    return '<div class="g"><span class="gl">RSI2</span>' + h + '</span><span class="gv num">' + num(r, 1) + "</span></div>";
  }
  function gauges(c, price, rsi) {
    return '<div class="gauges">' + lineGauge("50일선", c.rows[0].price, price) + lineGauge("200일선", c.rows[1].price, price) + rsiGauge(rsi) + "</div>";
  }

  // ── ④ 흐름: 60거래일 띠 + 밤 비율 ─────────
  var histSel = null;
  function histLine(r) {
    var d = new Date(r.date + "T12:00:00Z");
    return N((d.getUTCMonth() + 1) + "/" + d.getUTCDate()) + "(" + WD[d.getUTCDay()] + ") · " + N("QQQ " + usd(r.close) + " · RSI2 " + num(r.rsi2, 1)) +
      " · " + em(r.state) + " " + U.word(r.state, r.weight) + (r.source === "역산" ? ' <span class="src">역산</span>' : "");
  }
  function hist() {
    var rs = state.recent || [];
    if (!rs.length) { $("hist").innerHTML = ""; return; }
    if (histSel == null || histSel >= rs.length) histSel = rs.length - 1;
    var h = "<h2><span>최근 " + rs.length + "거래일</span></h2><div class=\"strip\" id=\"strip\">";
    rs.forEach(function (r, i) {
      h += '<span class="b b-' + r.state + (r.state === "hunt" && r.weight === 50 ? " half" : "") + (i === histSel ? " sel" : "") +
           '" data-i="' + i + '" title="' + r.date + " " + U.word(r.state, r.weight) + '"></span>';
    });
    h += '</div><div class="ends num"><span>' + md(rs[0].date) + "</span><span>" + md(rs[rs.length - 1].date) + "</span></div>";
    h += '<div class="pick">' + histLine(rs[histSel]) + "</div>";
    h += '<div class="keys"><span class="b b-shade"></span>그늘<span class="b b-day"></span>낮<span class="b b-night"></span>밤<span class="b b-hunt"></span>사냥' +
      (rs.some(function (r) { return r.state === "hunt" && r.weight === 50; }) ? '<span class="b b-hunt half"></span>사냥 50%(12/22까지 옛 규칙)' : "") + "</div>";
    $("hist").innerHTML = h;
  }
  function pickAt(x, y) {
    var el = document.elementFromPoint(x, y);
    var b = el && el.closest && el.closest("#strip [data-i]");
    if (!b) return;
    var i = +b.getAttribute("data-i");
    if (i !== histSel) { histSel = i; hist(); }
  }
  $("hist").addEventListener("pointerdown", function (e) { pickAt(e.clientX, e.clientY); });
  $("hist").addEventListener("pointermove", function (e) { if (e.pointerType === "mouse" || e.buttons) pickAt(e.clientX, e.clientY); });

  function regime() {
    var r = state.night_ratio || {}, h = "<h2><span>밤 비율</span></h2><div class=\"ratio\">";
    [["1m", "1개월"], ["3m", "3개월"], ["12m", "12개월"]].forEach(function (k) {
      var x = r[k[0]];
      h += '<div><div class="k">' + k[1] + '</div><div class="v num">' + (x == null ? "–" : x.toFixed(1) + "%") + "</div></div>";
    });
    h += '</div><div class="legend"><span>10%대</span> → 확장기, 룰이 거의 작동하지 않는 구간<br>' +
         "<span>30% 이상</span> → 침체 신호, 룰이 돈을 벌기 시작하는 구간</div>";
    $("regime").innerHTML = h;
  }

  // ── ⑤ 휴장 갭 예상 · NQ 선물 ──────────────
  // 휴장·개장 전에는 core 의 v.gap 을 쓰고, 정규장 중에는 같은 식으로 계산만 해서 회색으로 둔다.
  function gapData(v) {
    if (v.mode === "gap") {
      var g = v.gap;
      if (!g.ok) return { msg: g.text };
      return { nq: g.nq, open: g.qqqOpen, tq: g.tqqqOpen, ev: g.eval, differs: g.differs, frozen: g.frozen ? g.frozenText : null };
    }
    var q = quotes && quotes.quotes && quotes.quotes.NQ, ref = state.nq_prev_settle;
    if (!q || typeof q.price !== "number" || !ref) return { msg: "선물 시세 없음" };
    var chg = q.price / ref - 1, open = state.qqq_prev_close * (1 + chg), ev = T.evaluate(state, open), c = v.confirmed;
    return { nq: { price: q.price, t: q.time * 1000, chg: chg, ref: ref }, open: open, tq: T.tqqqAt(state, open), ev: ev,
             differs: ev.state !== c.state || ev.weight !== c.weight, frozen: null };
  }
  function gapCard(v) {
    var el = $("gap"), off = v.mode !== "gap", d = gapData(v), h = "";
    var tag = v.mode === "gap" ? '<span class="tag">' + badgeHtml(U.badge(v)) + "</span>"
            : v.mode === "stale" ? '<span class="tag off">기준 데이터 멈춤</span>'
            : '<span class="tag off">정규장 중 · 휴장 때만 씀</span>';
    var right = v.mode === "gap" && v.next ? '<span class="t num">개장 ' + kstDay(Date.parse(v.next.open_utc)) + " " + kstHM(Date.parse(v.next.open_utc)) + "</span>" : "";
    h += '<div class="ch">' + tag + right + "</div>";
    if (d.msg) {
      h += '<div class="off-msg">' + d.msg + "</div>";
    } else {
      var tPrev = state.tqqq_prev_close, qPrev = state.qqq_prev_close;
      h += '<div class="gp">';
      h += '<div><div class="k">' + ICON.fut + 'NQ 선물</div><div class="v num">' + num(d.nq.price, 2) + ' <small class="' + cls(d.nq.chg) + '">' + pct(d.nq.chg) + "</small></div></div>";
      h += '<div><div class="k">예상 상태</div><div class="v">' + em(d.ev.state) + " " + U.word(d.ev.state, d.ev.weight) +
           " <small>" + (d.differs ? '<span class="down">바뀜</span>' : "동일") + "</small></div></div>";
      h += '<div><div class="k">예상 시가 TQQQ</div><div class="v num">' + usd(d.tq) + ' <small class="' + cls(d.tq / tPrev - 1) + '">' + pct(d.tq / tPrev - 1) + "</small></div></div>";
      h += '<div><div class="k">예상 시가 QQQ</div><div class="v num">' + usd(d.open) + ' <small class="' + cls(d.open / qPrev - 1) + '">' + pct(d.open / qPrev - 1) + "</small></div></div>";
      h += '<div><div class="k">' + ICON.rsi + '예상 RSI2</div><div class="v num">' + num(d.ev.rsi2, 1) + "</div></div>";
      h += "</div>";
      if (d.frozen) h += '<div class="off-msg">' + d.frozen + "</div>";
      h += '<div class="meta">' + ICON.clock + N("선물 " + when(d.nq.t)) + " · 선물과 현물은 차이가 있어 어긋날 수 있음</div>";
    }
    el.className = "card gapc" + (off ? " off" : "");
    el.innerHTML = h;
  }

  // ── ⑥ 각오 ────────────────────────────────
  function resolve() {
    $("resolve").innerHTML = "<h2><span>1999~2026 QQQ 검증</span></h2>" +
      "<p><b>사냥 승률 74% · 평균 +4.0% · 최악 -36%</b><br><small>114번 = 3배 계산 56번 + TQQQ 실물 58번 · 최악은 3배 계산(2001년 9월)</small><br>" +
      "최대 평가손실: -54% (2004년 이후) / -81% (1999년 포함)<br><small>-54%는 TQQQ 실물(2018년 8~12월) · -81%는 3배 계산(2000년 3월~2001년 9월)</small></p>" +
      "<dl><dt>룰이 지는 구간</dt><dd>25% 넘는 급락이 없는 강세장<br>2010~2019년에 3배 단순보유 대비 연 7%p 뒤처졌다(연 42% 대 49%). 설계대로다." +
      "<br><small>TQQQ 실물, 2010-02-12부터 · 그동안 QQQ 최대 하락 -23%</small></dd>" +
      "<dt>사냥이 아픈 때</dt><dd>닷컴 하락장에서도 사냥은 벌었다. 2000~2002년 계좌는 사냥이 있으면 -56%, 없으면 -86%." +
      "<br>대신 한 번에 -36%를 맞은 적이 있고, 2006년엔 세 번 다 져서 -18%였다." +
      "<br><small>모두 3배 계산 · 닷컴 사냥 24번, 승률 71%, 평균 +6.3%</small></dd></dl>" +
      "<p><small>기준: 지금 규칙(사냥 100%) · 1999-03 ~ 2026-12-21 · 종가에 판정하고 그 종가에 매매 · 매매비용과 세금은 빼지 않음 · " +
      "3배 계산 = 2010-02-12 전, QQQ 하루 수익의 3배에서 펀드 운용비와 이자를 뺀 값</small></p>";
  }

  function fx(v) {
    var f = v.fx;
    $("fx").innerHTML = ICON.fx + (f ? 'USD/KRW <span class="v num">' + num(f.price, 2) + "</span> " +
      N(f.live ? when(f.t) : md(f.date)) : "USD/KRW –");
  }

  // ── ⓘ (눌러야 보임) ───────────────────────
  function info(v) {
    var p = !proxyUrl ? "프록시 주소 미설정"
          : lastOk && lastTry === lastOk ? "연결됨 · " + when(lastOk) + " 받음"
          : "끊김 · 마지막 시도 " + when(lastTry);
    $("infoBody").innerHTML =
      "<p><b>판정</b> 장중 상태는 참고용. 주문은 마감 직전 종가로 판단한다. 장중에 선을 넘었다가 종가에 되돌아오는 경우가 있다.</p>" +
      "<p><b>룰</b> 50·200일선 하나라도 위(초과) = 낮(TQQQ 100%), 둘 다 같거나 아래 = 밤(현금). 밤에 골든크로스(그 종가를 넣은 50일선 > 200일선)면 RSI2 15 미만, 데드크로스(같거나 아래)면 RSI2 5 미만에 사냥(TQQQ 100%). RSI2 50 초과면 전량 매도, 그 사이는 유지. 사냥 중 선 회복 = 청산 없이 낮(그늘선 위면 그늘). RSI2 = Wilder 기간 2.</p>" +
      "<p><b>2026-12-23 규칙 변경: 🏹 사냥 한 단계</b> 사냥 50%·100% 두 단계를 TQQQ 100% 하나로. 크로스는 시작할 때만 보고, 사냥 중에 데드크로스로 바뀌어도 안 판다. 골든크로스 경계 = (직전 199개 합 − 4 × 직전 49개 합) ÷ 3</p>" +
      "<p><b>2026-12-20 규칙 추가: ⛱️ 그늘</b> ☀️ 낮인데 QQQ 종가가 200일선 × 1.20보다 높으면 TQQQ 50%. 아니면 100%. (200일선은 그 종가를 넣은 값, 같으면 낮. 그늘선 = 1.2 × 직전 199개 합 ÷ 198.8)</p>" +
      "<p><b>가격</b> 이동평균·RSI2·$ 는 전부 배당조정(수정주가) 종가 기준이라 증권사 차트의 $ 와 다를 수 있다. 판단은 % 로. 기준선 표의 가격은 그 가격으로 마감하면 상태가 바뀌는 값('선 …'은 지금 이동평균 값).</p>" +
      "<p><b>맨 위 가격</b> 보기용 (판정은 정규장 가격·종가로만). 정규장 실시간 → 프리장·애프터장 체결(10분 안) → 선물 추정(≈, 가장 최근 체결 × NQ 지금 ÷ 그 시각 NQ 5분봉) → 확정 종가 순으로 되는 것을 쓴다. 큰 % 는 가장 최근 정규장 종가 대비.</p>" +
      "<p><b>추정</b> TQQQ 실시간 시세가 없으면 TQQQ = 전일 종가 × (1 + 3 × QQQ 변화율)로 추정하고 '추정'이라고 표시한다. 기준선 표의 TQQQ 값도 같은 식이다.</p>" +
      "<p><b>휴장 갭</b> 맨 아래 카드. 예상 시가 = 전일 종가 × (NQ 선물 ÷ 전일 현물 마감 시각 NQ " + num(state.nq_prev_settle, 2) + "). 선물과 현물은 베이시스 차이가 있어 어긋날 수 있다. 정규장 중에는 계산만 하고 회색으로 둔다. 기준선은 휴장 때도 예상 시가가 아니라 확정 종가 기준.</p>" +
      "<p><b>데이터</b> 기준: yfinance 일봉, GitHub Actions 가 매일 07:00 KST 에 기록 (마지막 " + v.asOf + " 종가, " + when(v.generatedAt) + " 기록). " +
      "실시간: 야후 시세 → Cloudflare 프록시, 30초마다 (NQ 선물은 약 10분 지연) · " + p + ".</p>" +
      (fakeNow != null ? "<p><b>시험 시계</b> " + T.fmtKst(now()) + "</p>" : "");
  }

  function render() {
    if (!state) {
      if (stateErr) $("bannerBody").innerHTML = '<div class="off-msg">state.json 을 불러오지 못했습니다 · ' + stateErr + "</div>";
      return;
    }
    var v = T.buildView(state, quotes, now(), status);
    freshBar(v); prices(); banner(v); todo(v); alerts(v); card(v); fx(v);
    hist(); regime(); gapCard(v); resolve(); info(v);
    window.__view = v;
  }

  // ── 데이터 받기 ───────────────────────────
  function get(url) {
    var ctl = new AbortController(), timer = setTimeout(function () { ctl.abort(); }, FETCH_TIMEOUT);
    return fetch(url, { cache: "no-store", signal: ctl.signal }).then(function (r) {
      clearTimeout(timer);
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    }, function (e) { clearTimeout(timer); throw e; });
  }

  function loadState() {
    get("data/status.json?t=" + Date.now()).then(function (d) { status = d; if (state) render(); }, function () { status = null; });   // 마지막 자동 갱신이 실패했나. 못 받아도 날짜로 따로 판정
    var c = get("data/chart.json?t=" + Date.now()).then(function (d) { chartData = d && d.rows && d.rows.length ? d : null; if (!chartData) chartFail(); },
      function () { chartData = null; chartFail(); });
    return get(stateUrl + (stateUrl.indexOf("?") < 0 ? "?" : "&") + "t=" + Date.now()).then(function (s) { rawState = s; state = T.divAdjust(rawState, quotes); stateErr = null; },
      function (e) { stateErr = String(e.message || e); }).then(function () { return c; });
  }

  function poll() {
    lastTry = now();
    if (!proxyUrl) { quotes = null; render(); return Promise.resolve(); }
    return get(proxyUrl).then(function (q) { quotes = q; lastOk = lastTry; },
      function () { quotes = null; })                     // 실패하면 옛 값을 버린다
      .then(function () { if (rawState) state = T.divAdjust(rawState, quotes); })   // 배당락일: 시세의 조정된 전날 종가로 비율(r50)
      .then(render);
  }

  loadState().then(function () { render(); return poll(); });
  setInterval(poll, POLL_MS);
  setInterval(function () { loadState().then(render); }, STATE_MS);
  setInterval(render, 15 * 1000);                          // 마감까지 남은 시간 · 멈춤 판정은 시계로도 바뀜
  document.addEventListener("visibilitychange", function () { if (!document.hidden) loadState().then(poll); });
})();

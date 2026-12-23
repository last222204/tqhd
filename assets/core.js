/* TQHD 판정 규칙 (JS 쪽) + 화면에 보여줄 내용 계산.
 * 같은 공식이 scripts/tqhd.py 에 있다. 둘은 tests/test_cross.py 로 대조한다 (오차 1e-9 이내).
 * 여기에는 DOM 이 없다: 브라우저(app.js)와 테스트(V8)가 똑같이 이 파일을 쓴다. */
var TQHD = (function () {
  "use strict";

  var FAST = 50, SLOW = 200, HUNT_GOLD = 15, HUNT_DEAD = 5, HUNT_EXIT = 50;
  var SHADE_K = 1.2;   // 2026-12-20 규칙 추가: ⛱️ 그늘 — ☀️ 낮인데 QQQ 종가가 200일선 × 1.20보다 높으면 TQQQ 50%. 아니면 100%.
  var DAY = "day", NIGHT = "night", HUNT = "hunt", SHADE = "shade";

  // 실시간 값이 '지금 값'으로 인정되는 최대 나이
  var QQQ_MAX_AGE = 5 * 60 * 1000;          // 장중 QQQ: 5분
  var NQ_MAX_AGE = 30 * 60 * 1000;          // 선물: 야후는 약 10분 지연 → 30분 넘게 그대로면 멈춘 것
  var CLOSE_GRACE = 2 * 60 * 1000;

  // ── RSI2 (Wilder) ─────────────────────────────
  function rsiFrom(g, l) {
    if (l === 0) return 100;
    return 100 - 100 / (1 + g / l);
  }

  function rsiStep(prevClose, avgGain, avgLoss, price) {
    var diff = price - prevClose;
    var gain = diff > 0 ? diff : 0;
    var loss = diff < 0 ? -diff : 0;
    var g = avgGain + (gain - avgGain) / 2;
    var l = avgLoss + (loss - avgLoss) / 2;
    return { rsi: rsiFrom(g, l), g: g, l: l };
  }

  // ── 이동평균 · 판정 ───────────────────────────
  function liveSma(sumPrev, n, price) { return (sumPrev + price) / n; }

  /* 두 선 다 같거나 아래(<=)면 밤. 하나라도 위(>)면 낮. */
  function isNight(price, smaFast, smaSlow) { return price <= smaFast && price <= smaSlow; }

  /* 종가가 (그 종가를 넣은) 200일선 × 1.2 보다 높으면(>) 그늘. 같으면 아님 */
  function isShade(price, smaSlow) { return price > SHADE_K * smaSlow; }

  /* 골든크로스 = 그 종가를 넣은 50일선 > 200일선. 사냥을 시작할 때만 본다. golden 을 안 넘기면 골든 취급(evaluate 는 늘 넘김) */
  function isGolden(s50, s200) { return s50 > s200; }
  function goldenPrice(base) { return (base.sum_prev_199 - 4 * base.sum_prev_49) / 3; }
  function nextState(prevState, prevWeight, night, rsi, shade, golden) {
    if (!night) return shade ? { state: SHADE, weight: 50 } : { state: DAY, weight: 100 };   // 사냥 중 선 회복도 청산 없이 낮(그늘선 위면 50%)
    if (prevState === HUNT) return rsi > HUNT_EXIT ? { state: NIGHT, weight: 0 } : { state: HUNT, weight: 100 };   // 사냥 중: 크로스 안 봄
    return rsi < (golden === false ? HUNT_DEAD : HUNT_GOLD) ? { state: HUNT, weight: 100 } : { state: NIGHT, weight: 0 };
  }

  function evaluate(base, price) {
    var s50 = liveSma(base.sum_prev_49, FAST, price);
    var s200 = liveSma(base.sum_prev_199, SLOW, price);
    var r = rsiStep(base.qqq_prev_close, base.wilder_avg_gain, base.wilder_avg_loss, price);
    var night = isNight(price, s50, s200), shade = isShade(price, s200), golden = isGolden(s50, s200);
    var st = nextState(base.prev_state, base.prev_weight, night, r.rsi, shade, golden);
    return { sma50: s50, sma200: s200, rsi2: r.rsi, night: night, shade: shade, golden: golden, state: st.state, weight: st.weight };
  }

  // ── 임계 가격 ─────────────────────────────────
  function crossPrice(sumPrev, n) { return sumPrev / (n - 1); }
  /* 그늘선: 종가 > 1.2 × (직전 199개 합 + 종가) ÷ 200 ⇔ 종가 > 1.2 × 직전 199개 합 ÷ 198.8 */
  function shadePrice(sumPrev199) { return SHADE_K * sumPrev199 / (SLOW - SHADE_K); }
  /* 화면용: 그늘이 켜지는 가장 낮은 센트(올림). 그 센트는 그늘, 1센트 아래는 아님 */
  function shadeCent(sumPrev199) {
    var h = shadePrice(sumPrev199), on = function (p) { return p * (SLOW - SHADE_K) > SHADE_K * sumPrev199; };
    var c = Math.ceil(Math.round(h * 1e6) / 1e4) / 100, k;
    for (k = 0; k < 3 && !on(c); k++) c = Math.round(c * 100 + 1) / 100;
    for (k = 0; k < 3 && on(Math.round(c * 100 - 1) / 100); k++) c = Math.round(c * 100 - 1) / 100;
    return c;
  }

  function rsiPrice(prevClose, avgGain, avgLoss, target) {
    var flat = rsiFrom(avgGain / 2, avgLoss / 2);
    var rs = target / (100 - target);
    if (target > flat) return prevClose + (rs * avgLoss - avgGain);
    if (target < flat) return prevClose - (avgGain / rs - avgLoss);
    return prevClose;
  }

  function levels(base) {
    var g = base.wilder_avg_gain, l = base.wilder_avg_loss, c = base.qqq_prev_close;
    return {
      sma50: crossPrice(base.sum_prev_49, FAST),
      sma200: crossPrice(base.sum_prev_199, SLOW),
      hunt_gold: rsiPrice(c, g, l, HUNT_GOLD),
      hunt_dead: rsiPrice(c, g, l, HUNT_DEAD),
      hunt_exit: rsiPrice(c, g, l, HUNT_EXIT),
      shade: shadePrice(base.sum_prev_199),
      golden: goldenPrice(base)
    };
  }

  /* 밤에서 사냥이 시작되는 경계 하나(r50): RSI2 15 가격까지 내려가도 골든크로스면 15, 아니면 5 */
  function huntEdge(base) {
    var lv = levels(base), p = lv.hunt_gold;
    var g = isGolden(liveSma(base.sum_prev_49, FAST, p), liveSma(base.sum_prev_199, SLOW, p));
    return { golden: g, rsi: g ? HUNT_GOLD : HUNT_DEAD, price: g ? p : lv.hunt_dead };
  }

  function same(a, b) { return a.state === b.state && a.weight === b.weight; }

  /* 지금 가격에서 아래·위로 가장 가까운 '상태가 바뀌는 가격'. */
  function changes(base, price) {
    var lv = levels(base), bps = [];
    for (var k in lv) if (isFinite(lv[k]) && lv[k] > 0) bps.push(lv[k]);
    bps.sort(function (a, b) { return a - b; });
    var cur = evaluate(base, price), down = null, up = null, i, e;
    for (i = bps.length - 1; i >= 0 && !down; i--) {
      if (bps[i] >= price) continue;
      e = evaluate(base, bps[i] * (1 - 1e-9));                 // 그 가격 바로 아래
      if (!same(e, cur)) down = { price: bps[i], state: e.state, weight: e.weight };
    }
    for (i = 0; i < bps.length && !up; i++) {
      if (bps[i] < price) continue;
      e = evaluate(base, bps[i] * (1 + 1e-9));                 // 그 가격 바로 위
      if (!same(e, cur)) up = { price: bps[i], state: e.state, weight: e.weight };
    }
    // ⛱️ 그늘선은 센트로: 올라가 그늘이 되는 가격 = 켜지는 가장 낮은 센트, 내려가 그늘이 끝나는 가격 = 그 1센트 아래
    var H = lv.shade, hc = shadeCent(base.sum_prev_199), near = function (x) { return x && Math.abs(x.price - H) < 1e-9; };
    if (near(up) && up.state === SHADE) up.price = hc;
    if (near(down) && cur.state === SHADE) down.price = Math.round(hc * 100 - 1) / 100;
    return { down: down, up: up };
  }

  /* r48: QQQ 배당락일(state.qqq_div = 다음 거래일 배당, adjust = 야후가 아직 조정 안 함)엔 기준 전부 × f
     r50: f = 야후의 조정된 전날 종가(quotes.QQQ.adj_prev, 그날 정규장이 열린 뒤) ÷ 실제 전날 종가. 없거나 0.99 ≤ f < 1 밖이면 1 − D/C(추정)
     (전일 종가 · 직전 49·199개 합 · Wilder 평균) — 그날 밤 봇 판정(배당조정 종가)과 같은 선. % 와 TQQQ 추정은 배당 전과 같음.
     한 번만: 이미 조정한 state(qqq_div.done)나 adjust 가 아니면 그대로 */
  function divRatio(state, quotes) {
    var q = quotes && quotes.quotes && quotes.quotes.QQQ, d = state.qqq_div;
    if (!q || !(q.adj_prev > 0) || etDate(q.time * 1000) !== d.date) return null;
    var f = q.adj_prev / state.qqq_prev_close;
    return f >= 0.99 && f < 1 - 2e-5 ? f : null;
  }
  function divAdjust(state, quotes) {
    var d = state && state.qqq_div;
    if (!d || !(d.amount > 0) || !d.adjust || d.done || !(state.qqq_prev_close > 0)) return state;
    var ratio = divRatio(state, quotes), f = ratio || 1 - d.amount / state.qqq_prev_close, s = {};
    for (var k in state) if (Object.prototype.hasOwnProperty.call(state, k)) s[k] = state[k];
    s.qqq_prev_raw = state.qqq_prev_close;
    ["qqq_prev_close", "sum_prev_49", "sum_prev_199", "wilder_avg_gain", "wilder_avg_loss"].forEach(function (k) { if (typeof s[k] === "number") s[k] = s[k] * f; });
    s.qqq_div = {}; for (var j in d) s.qqq_div[j] = d[j];
    s.qqq_div.done = true; s.qqq_div.f = f;
    if (ratio) { s.qqq_div.amount = state.qqq_prev_close * (1 - f); s.qqq_div.presumed = false; s.qqq_div.by = "ratio"; }
    return s;
  }
  function tqqqAt(base, qqqPrice) {
    if (!base.tqqq_prev_close) return null;
    return base.tqqq_prev_close * (1 + 3 * (qqqPrice / base.qqq_prev_close - 1));
  }

  // ── 시간 ──────────────────────────────────────
  function ms(iso) { return Date.parse(iso); }

  function pad(n) { return (n < 10 ? "0" : "") + n; }

  /* 한국 시간 표기 (한국은 서머타임 없음 → UTC+9 고정). */
  function fmtKst(t, withDate) {
    if (t == null) return "–";
    var d = new Date(t + 9 * 3600 * 1000);
    var hm = pad(d.getUTCHours()) + ":" + pad(d.getUTCMinutes());
    return withDate === false ? hm : (d.getUTCMonth() + 1) + "/" + d.getUTCDate() + " " + hm;
  }

  /* 미국 동부 시간의 날짜 (서머타임: 3월 둘째 일요일 ~ 11월 첫째 일요일). */
  function nthSunday(y, m, n) {
    var d = new Date(Date.UTC(y, m, 1));
    var first = (7 - d.getUTCDay()) % 7 + 1;
    return first + 7 * (n - 1);
  }
  function etOffsetHours(t) {
    var y = new Date(t).getUTCFullYear();
    var start = Date.UTC(y, 2, nthSunday(y, 2, 2), 7);       // 02:00 EST = 07:00 UTC
    var end = Date.UTC(y, 10, nthSunday(y, 10, 1), 6);       // 02:00 EDT = 06:00 UTC
    return (t >= start && t < end) ? -4 : -5;
  }
  function etDate(t) {
    var d = new Date(t + etOffsetHours(t) * 3600 * 1000);
    return d.getUTCFullYear() + "-" + pad(d.getUTCMonth() + 1) + "-" + pad(d.getUTCDate());
  }
  function weekdayOf(isoDate) { return new Date(isoDate + "T12:00:00Z").getUTCDay(); }

  // ── 지금 어떤 때인가 ──────────────────────────
  /* live   : as_of 다음 거래일 장중
     closed : 그 거래일 장 마감 뒤, 아직 Actions 가 기록 전
     gap    : 다음 거래일 개장 전 (주말·휴장·장 시작 전)
     stale  : state.json 이 한 거래일 넘게 뒤처짐 (Actions 멈춤) */
  function marketMode(state, now) {
    var ss = (state.calendar && state.calendar.sessions) || [];
    var asOf = state.as_of, lastStarted = -1, i;
    for (i = 0; i < ss.length; i++) if (ms(ss[i].open_utc) <= now) lastStarted = i;
    var next = null;
    for (i = 0; i < ss.length; i++) if (ms(ss[i].open_utc) > now) { next = ss[i]; break; }
    var asOfIdx = -1;
    for (i = 0; i < ss.length; i++) if (ss[i].date === asOf) asOfIdx = i;
    if (asOfIdx < 0 || (!next && lastStarted === ss.length - 1 && now > ms(ss[ss.length - 1].close_utc))) {
      return { mode: "stale", session: null, next: next };
    }
    if (lastStarted <= asOfIdx) {
      return { mode: "gap", session: ss[asOfIdx], next: next, reason: gapReason(state, now, next) };
    }
    if (lastStarted === asOfIdx + 1) {
      var s = ss[lastStarted];
      return { mode: now < ms(s.close_utc) ? "live" : "closed", session: s, next: next };
    }
    return { mode: "stale", session: ss[lastStarted], next: next };
  }

  /* 자료가 제때 갱신됐나 (r51). 거래일은 state.json 의 달력으로 셈 → 미국 휴장일·주말은 안 늦은 것.
     behind : 이미 끝난 거래일의 종가가 state 에 없음
     failed : 마지막 자동 갱신이 실패로 끝남 (data/status.json, 그 뒤 새로 만든 state 가 없을 때)
     stop   : 맨 위 경고 "자료가 ○/○에 멈춤" = behind 이면서, 갱신이 실패했거나 마감 뒤 UPDATE_GRACE 가 지남
              (마감 직후엔 봇이 돌기 전이라 하루 늦은 게 정상 → 그 시간은 봐줌)
     soft   : 갱신은 실패했지만 끝난 거래일 종가는 다 있음 → 작은 안내만 */
  var UPDATE_GRACE = 7 * 3600 * 1000;
  function freshness(state, status, now) {
    var ss = (state.calendar && state.calendar.sessions) || [], missed = null, known = false;
    for (var i = 0; i < ss.length; i++) {
      if (ss[i].date === state.as_of) known = true;
      if (!missed && ss[i].date > state.as_of && ms(ss[i].close_utc) <= now) missed = ss[i];
    }
    var failed = !!(status && status.ok === false && ms(status.at) > ms(state.generated_at));
    var behind = !known || !!missed;
    var late = !known || (!!missed && now >= ms(missed.close_utc) + UPDATE_GRACE);
    return { asOf: state.as_of, behind: behind, late: late, failed: failed, stop: behind && (late || failed), soft: failed && !behind };
  }

  function gapReason(state, now, next) {
    var d = etDate(now), wd = weekdayOf(d), hs = (state.calendar && state.calendar.holidays) || [];
    for (var i = 0; i < hs.length; i++) if (hs[i].date === d) return { kind: "holiday", name: hs[i].name };
    if (wd === 0 || wd === 6) return { kind: "weekend", name: "주말" };
    if (next && next.date === d) return { kind: "premarket", name: "장 시작 전" };
    return { kind: "afterhours", name: "장 마감 후" };
  }

  // ── 화면 내용 ─────────────────────────────────
  var STATE_LABEL = { shade: "⛱️ 그늘", day: "☀️ 낮", night: "🌙 밤", hunt: "🏹 사냥" };
  function stateText(s, w) {
    if (!s) return "–";
    return STATE_LABEL[s] + (s === HUNT && w === 50 ? " 50%" : "");   // 50% 는 옛 기록(r50 전)만
  }
  function action(s, w) {
    if (s === SHADE) return "TQQQ 50% 보유";
    if (s === DAY) return "TQQQ 100% 보유";
    if (s === NIGHT) return "전액 현금";
    if (s === HUNT) return "TQQQ " + w + "% 보유";
    return "";
  }

  function quoteOf(quotes, key) {
    if (!quotes || !quotes.quotes) return null;
    var q = quotes.quotes[key];
    if (!q || typeof q.price !== "number" || !(q.price > 0) || typeof q.time !== "number") return null;
    return { price: q.price, t: q.time * 1000 };
  }

  /* 화면 전체에 필요한 값. quotes 가 null 이면 프록시 실패. now 는 epoch ms. */
  function buildView(state, quotes, now, status) {
    var base = state;
    var mm = marketMode(state, now);
    var conf = state.confirmed;
    var v = {
      mode: mm.mode, session: mm.session, next: mm.next, reason: mm.reason || null,
      confirmed: { state: conf.state, weight: conf.weight, text: stateText(conf.state, conf.weight),
                   date: conf.date, close: conf.close, rsi2: conf.rsi2 },
      generatedAt: ms(state.generated_at), asOf: state.as_of,
      proxyOk: !!(quotes && quotes.quotes),
      live: null, gap: null, ref: null, warnings: [], fresh: freshness(state, status, now),
      qqq: null, tqqq: null, fx: null, nq: null
    };
    var qqq = quoteOf(quotes, "QQQ"), tqqq = quoteOf(quotes, "TQQQ");
    var nq = quoteOf(quotes, "NQ"), fx = quoteOf(quotes, "USDKRW");

    // 환율: 실시간 → 없으면 state.json 의 마지막 값
    if (fx) v.fx = { price: fx.price, t: fx.t, live: true };
    else if (state.usdkrw) v.fx = { price: state.usdkrw.price, date: state.usdkrw.date, live: false };

    if (mm.mode === "stale") v.fresh.stop = true;

    if (mm.mode === "live" || mm.mode === "closed") {
      var s = mm.session;
      var fresh;
      if (!v.proxyOk) {
        v.live = { ok: false, why: "disconnected", text: "실시간 연결 끊김, 전일 종가 기준만 유효" };
      } else if (!qqq) {
        v.live = { ok: false, why: "missing", text: "실시간 QQQ 가격 없음, 전일 종가 기준만 유효" };
      } else {
        fresh = mm.mode === "live"
          ? (qqq.t >= ms(s.open_utc) && now - qqq.t <= QQQ_MAX_AGE)
          : (qqq.t >= ms(s.close_utc) - CLOSE_GRACE);
        if (!fresh) {
          v.live = { ok: false, why: "frozen", lastT: qqq.t,
                     text: "데이터 멈춤 · 마지막 갱신 " + fmtKst(qqq.t) + " (KST), 전일 종가 기준만 유효" };
        } else {
          var e = evaluate(base, qqq.price);
          v.live = { ok: true, t: qqq.t, price: qqq.price, eval: e, text: stateText(e.state, e.weight),
                     differs: !same(e, conf), closing: mm.mode === "closed" };
          v.ref = { kind: mm.mode === "live" ? "now" : "close", price: qqq.price, t: qqq.t };
        }
      }
      if (qqq && v.live && v.live.ok) v.qqq = { price: qqq.price, t: qqq.t };
      if (tqqq && v.live && v.live.ok && (mm.mode === "live" ? (tqqq.t >= ms(s.open_utc) && now - tqqq.t <= QQQ_MAX_AGE)
                                         : tqqq.t >= ms(s.close_utc) - CLOSE_GRACE)) {
        v.tqqq = { price: tqqq.price, t: tqqq.t };
      }
    }

    if (mm.mode === "gap") {
      var g = { reason: mm.reason, next: mm.next, ok: false, frozen: false, text: "" };
      var ref = state.nq_prev_settle, refT = state.nq_prev_settle_time ? ms(state.nq_prev_settle_time) : null;
      if (!v.proxyOk) {
        g.text = "실시간 연결 끊김, 선물 값을 받지 못했습니다";
      } else if (!nq) {
        g.text = "선물 시세 없음";
      } else if (!ref) {
        g.text = "기준 정산가가 없어 예상치를 낼 수 없습니다";
      } else if (refT && nq.t <= refT) {
        g.text = "선물도 휴장 · 마지막 값 " + fmtKst(nq.t) + " (전일 마감 이후 거래 없음)";
        g.frozen = true;
      } else {
        g.ok = true;
        g.frozen = now - nq.t > NQ_MAX_AGE;
        var chg = nq.price / ref - 1;
        var open = state.qqq_prev_close * (1 + chg);
        var ev = evaluate(base, open);
        g.nq = { price: nq.price, t: nq.t, chg: chg, ref: ref };
        g.qqqOpen = open;
        g.tqqqOpen = tqqqAt(base, open);
        g.eval = ev;
        g.text = stateText(ev.state, ev.weight);
        g.differs = !same(ev, conf);
        if (g.frozen) g.frozenText = "선물도 휴장 · 마지막 값 " + fmtKst(nq.t) + " (KST) 기준";
        v.ref = { kind: "open", price: open, t: nq.t };
      }
      v.gap = g;
    }

    // 기준선 카드 (state 가 멈췄으면 계산하지 않음)
    if (mm.mode !== "stale") v.card = card(base, v.ref);
    return v;
  }

  // ── 맨 위 가격 칸 (보기용 · 판정에는 안 씀) ──
  /* TQQQ · QQQ 각각, 위에서부터 되는 것:
       regular  정규장 실시간 (5분 안의 정규장 가격)
       pre/post 프리장·애프터장 실시간 (10분 안의 시간외 체결)
                TQQQ 만 멈췄으면 QQQ 시간외 가격의 3배 환산 (est)
       futures  선물 추정: 가장 최근 실제 체결 (P0, t0) 과 그 직전 선물 5분봉 F0 → P0 × F / F0
       close    가장 최근 정규장 종가
     chg 는 가장 최근 정규장 종가(base) 대비. close 일 때만 그 전 종가 대비. */
  var EXT_MAX_AGE = 10 * 60 * 1000;
  var PRE_SPAN = 5.5 * 3600 * 1000, POST_SPAN = 4 * 3600 * 1000;   // 04:00 ~ 개장, 마감 ~ +4시간 (조기 폐장도 같음)
  var BAR = 5 * 60 * 1000, ANCHOR_SLACK = 60 * 1000, ANCHOR_MAX_GAP = 30 * 60 * 1000;

  function tradeOf(x) {
    return x && typeof x.price === "number" && x.price > 0 && typeof x.time === "number" ? { price: x.price, t: x.time * 1000 } : null;
  }

  /* 지금이 어느 구간인지: regular | pre | post | none, 가장 최근에 끝난 정규장(last), 그다음 정규장 개장 시각(afterLast) */
  function sessionPhase(state, now) {
    var ss = (state.calendar && state.calendar.sessions) || [], i, s, o, c, li = -1;
    var out = { phase: "none", session: null, last: null, afterLast: null };
    for (i = 0; i < ss.length; i++) {
      s = ss[i]; o = ms(s.open_utc); c = ms(s.close_utc);
      if (c <= now) { out.last = s; li = i; }
      if (o <= now && now < c) { out.phase = "regular"; out.session = s; }
      else if (o - PRE_SPAN <= now && now < o) { out.phase = "pre"; out.session = s; }
      else if (c <= now && now < c + POST_SPAN) { out.phase = "post"; out.session = s; }
    }
    if (li >= 0 && li + 1 < ss.length) out.afterLast = ms(ss[li + 1].open_utc);
    return out;
  }

  /* 가장 최근 정규장 종가: 프록시의 오늘 종가 → 프록시 정규장 가격(마감 시각 이후 찍힌 것) → state.json 확정 종가 */
  function lastClose(state, q, ph, stateClose) {
    var L = ph.last, lc = L ? ms(L.close_utc) : null, rc, rp;
    if (q && L) {
      rc = tradeOf(q.regular_close);
      if (rc && rc.t >= lc - CLOSE_GRACE && (ph.afterLast == null || rc.t < ph.afterLast)) return { price: rc.price, date: L.date, t: rc.t };
      rp = tradeOf(q);
      if (rp && rp.t >= lc - CLOSE_GRACE && (ph.afterLast == null || rp.t < ph.afterLast)) return { price: rp.price, date: L.date, t: rp.t };
    }
    if (stateClose == null) return null;
    return { price: stateClose, date: state.as_of, t: state.as_of_close_utc ? ms(state.as_of_close_utc) : null, fromState: true };
  }

  /* 선물 5분봉 [[초, 값], ...] 에서 t0 바로 전에 끝난 봉의 종가 */
  function futuresAt(bars, t0) {
    var best = null;
    for (var i = 0; bars && i < bars.length; i++) {
      var end = bars[i][0] * 1000 + BAR;
      if (end <= t0 + ANCHOR_SLACK && (!best || end > best.end)) best = { price: bars[i][1], end: end };
    }
    return best && t0 - best.end <= ANCHOR_MAX_GAP ? best.price : null;
  }

  function bestPrices(state, quotes, now) {
    var ph = sessionPhase(state, now), all = quotes && quotes.quotes ? quotes.quotes : null;
    var rq = all && all.QQQ, rt = all && all.TQQQ, nqRaw = all && all.NQ;
    var qBase = lastClose(state, rq, ph, state.qqq_prev_close);
    var tBase = lastClose(state, rt, ph, state.tqqq_prev_close);

    function pick(raw, base) {
      if (!raw || !base) return null;
      var s = ph.session, reg = tradeOf(raw), last = tradeOf(raw.last);
      if (ph.phase === "regular" && reg && reg.t >= ms(s.open_utc) && now - reg.t <= QQQ_MAX_AGE) {
        return { price: reg.price, t: reg.t, kind: "regular" };
      }
      if (ph.phase === "pre" || ph.phase === "post") {
        var from = ph.phase === "pre" ? ms(s.open_utc) - PRE_SPAN : ms(s.close_utc);
        if (last && last.t >= from - ANCHOR_SLACK && now - last.t <= EXT_MAX_AGE) return { price: last.price, t: last.t, kind: ph.phase };
      }
      return null;
    }
    function out(p, base, extra) {
      var o = { price: p.price, chg: p.price / base.price - 1, kind: p.kind, t: p.t, base: base.price, baseDate: base.date, est: !!p.est };
      for (var k in extra) o[k] = extra[k];
      return o;
    }
    function closeOut(base, prev) {
      return { price: base.price, chg: prev ? base.price / prev - 1 : null, kind: "close", t: base.t, base: base.price,
               baseDate: base.date, est: false };
    }
    function via3x(qPrice, qb, tb) { return tb.price * (1 + 3 * (qPrice / qb.price - 1)); }

    var q = pick(rq, qBase), t = pick(rt, tBase), res = { qqq: null, tqqq: null, phase: ph.phase };
    if (q) res.qqq = out(q, qBase);
    if (t) res.tqqq = out(t, tBase);
    // TQQQ 만 멈춤: QQQ 실시간(정규장·시간외)에서 3배 환산
    if (!t && q && tBase) res.tqqq = out({ price: via3x(q.price, qBase, tBase), t: q.t, kind: q.kind, est: true }, tBase, { via: "qqq" });

    // 선물 추정
    if (!res.qqq || !res.tqqq) {
      var f = tradeOf(nqRaw), fut = null;
      if (f && now - f.t <= NQ_MAX_AGE && qBase) {
        var lastQ = rq ? tradeOf(rq.last) : null, anchor = lastQ && lastQ.t >= (qBase.t || 0) ? lastQ : { price: qBase.price, t: qBase.t };
        var F0 = anchor.t != null ? futuresAt(nqRaw.bars, anchor.t) : null;
        if (F0 == null && state.nq_prev_settle && state.qqq_prev_close) {          // 5분봉이 없으면 state.json 의 기준점 (휴장 갭 칸과 같은 식)
          anchor = { price: state.qqq_prev_close, t: state.nq_prev_settle_time ? ms(state.nq_prev_settle_time) : null, fromState: true };
          F0 = state.nq_prev_settle;
        }
        if (F0 && f.t > (anchor.t || 0)) {
          var qEst = anchor.price * (f.price / F0);
          var lastT = rt ? tradeOf(rt.last) : null, t0p;
          if (anchor.fromState) t0p = state.tqqq_prev_close ? { price: state.tqqq_prev_close } : null;
          else if (lastT && Math.abs(lastT.t - anchor.t) <= ANCHOR_MAX_GAP) t0p = lastT;
          var tEst = t0p ? t0p.price * (1 + 3 * (qEst / anchor.price - 1)) : (tBase ? via3x(qEst, qBase, tBase) : null);
          fut = { q: qEst, t: tEst, at: f.t, anchor: { p0: anchor.price, t0: anchor.t, f0: F0, f: f.price, fromState: !!anchor.fromState } };
        }
      }
      if (!res.qqq && fut) res.qqq = out({ price: fut.q, t: fut.at, kind: "futures", est: true }, qBase, { anchor: fut.anchor });
      if (!res.tqqq && fut && fut.t != null && tBase) res.tqqq = out({ price: fut.t, t: fut.at, kind: "futures", est: true }, tBase, { anchor: fut.anchor });
    }

    // 확정 종가: 그 전 종가 대비 (state 보다 새 종가면 state 종가가 그 전 종가)
    if (!res.qqq && qBase) res.qqq = closeOut(qBase, qBase.date === state.as_of ? closeBeforeOf(state, state.as_of) : state.qqq_prev_close);
    if (!res.tqqq && tBase) res.tqqq = closeOut(tBase, tBase.date === state.as_of ? null : state.tqqq_prev_close);
    return res;
  }

  /* recent 띠에서 그 날보다 앞선 마지막 종가 */
  function closeBeforeOf(state, date) {
    var rs = state.recent || [];
    for (var i = rs.length - 1; i >= 0; i--) if (rs[i].date < date) return rs[i].close;
    return null;
  }

  function card(base, ref) {
    var lv = levels(base), he = huntEdge(base), prev = base.qqq_prev_close, p = ref ? ref.price : null;
    var e = evaluate(base, p != null ? p : prev);
    function row(key, label, price, line) {
      return { key: key, label: label, price: price, line: line,
               fromRef: p != null ? price / p - 1 : null, fromPrev: price / prev - 1,
               tqqq: tqqqAt(base, price) };
    }
    return {
      prev: prev, ref: ref, refChg: p != null ? p / prev - 1 : null,
      sma50: e.sma50, sma200: e.sma200, rsi2: p != null ? e.rsi2 : null,
      rows: [
        row("sma50", "50일선", lv.sma50, e.sma50),
        row("sma200", "200일선", lv.sma200, e.sma200),
        row("hunt", "사냥 시작 (RSI2 " + he.rsi + ")", he.price),
        row("hunt_exit", "사냥 청산 (RSI2 50)", lv.hunt_exit),
        row("shade", "그늘선 (200일선 × 1.2)", shadeCent(base.sum_prev_199), e.sma200 * SHADE_K)   // 그늘이 켜지는 가장 낮은 센트
      ],
      changes: changes(base, p != null ? p : prev),
      goldenEdge: goldenPrice(base),
      huntStart: he, hunting: base.prev_state === HUNT,
      basisIsPrev: p == null,
      tqqqPrev: base.tqqq_prev_close
    };
  }

  return {
    FAST: FAST, SLOW: SLOW, HUNT_GOLD: HUNT_GOLD, HUNT_DEAD: HUNT_DEAD, huntEdge: huntEdge, HUNT_EXIT: HUNT_EXIT, SHADE_K: SHADE_K,
    rsiFrom: rsiFrom, rsiStep: rsiStep, liveSma: liveSma, isNight: isNight, isShade: isShade, nextState: nextState,
    shadePrice: shadePrice, shadeCent: shadeCent,
    evaluate: evaluate, crossPrice: crossPrice, rsiPrice: rsiPrice, levels: levels, changes: changes,
    tqqqAt: tqqqAt, divAdjust: divAdjust, goldenPrice: goldenPrice, isGolden: isGolden, freshness: freshness, marketMode: marketMode, buildView: buildView, card: card,
    bestPrices: bestPrices, sessionPhase: sessionPhase, futuresAt: futuresAt, stateText: stateText, action: action,
    fmtKst: fmtKst, etDate: etDate
  };
})();

if (typeof module !== "undefined" && module.exports) module.exports = TQHD;

"""검증 2 (파이썬 ↔ JS 60일 대조, 1e-9) · 검증 4 (JS 임계 왕복) · 검증 5 (실시간 끊김·멈춤·휴장 처리)."""
import copy
from datetime import date, datetime, timezone

import pytest

import tqhd as T
import update_state as U
from test_rules import SHADE_RULE, HV, RULE2
from test_rules import base as rbase

TOL = 1e-9


def ms(y, mo, d, h, mi=0):
    return int(datetime(y, mo, d, h, mi, tzinfo=timezone.utc).timestamp() * 1000)


# ── 검증 2: 과거 60일 전부 대조 ────────────────
def test_python_js_same_on_last_60_days(prices, js):
    q = prices["qqq"]
    frame = U.compute(q)
    n = len(q)
    checked = 0
    for t in range(n - 60, n):
        base = U.base_at(q, frame, t - 1)
        price = float(q.iloc[t])
        want = frame.iloc[t]
        py = T.evaluate(base, price)
        jv = js("evaluate", base, price)
        for k in ("sma50", "sma200", "rsi2"):
            assert abs(py[k] - want[k]) <= TOL, (q.index[t], k, py[k], want[k])
            assert abs(jv[k] - py[k]) <= TOL, (q.index[t], k, jv[k], py[k])
        assert py["state"] == jv["state"] == want["state"], q.index[t]
        assert py["weight"] == jv["weight"] == want["weight"], q.index[t]
        jl = js("levels", base)                                   # 임계 가격도 같은지
        assert abs(jl["sma50"] - T.cross_price(base["sum_prev_49"], 50)) <= TOL
        assert abs(jl["sma200"] - T.cross_price(base["sum_prev_199"], 200)) <= TOL
        for key, tg in (("hunt_gold", 15.0), ("hunt_dead", 5.0), ("hunt_exit", 50.0)):
            pyp = T.rsi_price(base["qqq_prev_close"], base["wilder_avg_gain"], base["wilder_avg_loss"], tg)
            assert abs(jl[key] - pyp) <= TOL
        assert abs(jl["shade"] - T.shade_price(base["sum_prev_199"])) <= TOL
        checked += 1
    assert checked == 60


def test_js_wilder_step_matches_python_known_values(js):
    c = [10, 11, 10.5, 12, 11]
    rsi, ag, al = T.wilder_rsi2(c)
    for i in range(3, 5):
        r = js("rsiStep", c[i - 1], ag[i - 1], al[i - 1], c[i])
        assert abs(r["rsi"] - rsi[i]) <= TOL and r["g"] == ag[i] and r["l"] == al[i]
    assert js("rsiFrom", 1, 0) == 100


@pytest.mark.parametrize("prev, w, night, rsi, expect", RULE2)
def test_js_rule2_same_as_python(js, prev, w, night, rsi, expect):
    assert js("nextState", prev, w, night, rsi) == {"state": expect[0], "weight": expect[1]}


@pytest.mark.parametrize("prev, w, night, rsi, hv, expect", SHADE_RULE)
def test_js_shade_rule_same_as_python(js, prev, w, night, rsi, hv, expect):
    assert js("nextState", prev, w, night, rsi, hv) == {"state": expect[0], "weight": expect[1]}


@pytest.mark.parametrize("prev, w", [("day", 100), ("shade", 50), ("hunt", 100), ("night", 0)])
@pytest.mark.parametrize("price", [119.99, 120.0, 120.0000001, 120.01, 130.0])
def test_js_shade_evaluate_same_as_python(js, prev, w, price):
    b = rbase(prev, w, s199=HV)
    jv, pv = js("evaluate", b, price), T.evaluate(b, price)
    assert (jv["state"], jv["weight"], jv["shade"]) == (pv["state"], pv["weight"], pv["shade"])


def test_js_shade_cent_is_lowest_shade_cent(js):
    for s199 in (HV, 136673.2, 99400.0, 123456.789):
        c = js("shadeCent", s199)
        b = rbase("day", 100, s199=s199)
        assert T.evaluate(b, c)["state"] == "shade" and T.evaluate(b, round(c - 0.01, 2))["state"] == "day", s199
    assert js("shadeCent", 136673.2) == 824.99                  # 12/18 기준 다음 종가 그늘선


@pytest.mark.parametrize("s199, price, night", [
    (19900.0, 100.0, True),          # ① 두 선 다 같음 → 밤
    (19900.0, 100.000001, False),
    (19701.0, 99.0, True),           # 200일선과 같음, 50일선 아래 → 밤
    (20099.0, 100.0, True),          # 50일선과 같음, 200일선 아래 → 밤
    (19701.0, 100.0, False),         # 50일선과 같음, 200일선 위 → 낮
    (19701.0, 98.999999, True),
])
def test_js_rule1_same_as_python(js, s199, price, night):
    b = rbase(s199=s199)
    jv, pv = js("evaluate", b, price), T.evaluate(b, price)
    assert jv["night"] is night and pv["night"] is night and jv["state"] == pv["state"]
    assert js("isNight", 3, 3, 3) is True and js("isNight", 3.0000001, 3, 3) is False


def test_rule3_card_percent_is_from_current_price(state, js):
    """③ 화면의 % 는 '지금 가격 대비' (배당조정 $ 를 증권사 차트와 맞춰 볼 필요 없게)."""
    v = js("buildView", state, quotes(LIVE_NOW - 20_000, qqq=640.0), LIVE_NOW)
    for r in v["card"]["rows"]:
        assert r["fromRef"] == pytest.approx(r["price"] / 640.0 - 1, abs=1e-12)
        assert r["fromPrev"] == pytest.approx(r["price"] / state["qqq_prev_close"] - 1, abs=1e-12)
    assert "배당조정" in state["price_basis"]


# ── 검증 4: JS 임계 가격을 넣으면 정말 바뀌는지 ──
def test_js_changes_round_trip(prices, js):
    q = prices["qqq"]
    frame = U.compute(q)
    found = 0
    for t in range(len(q) - 60, len(q)):
        base = U.base_at(q, frame, t - 1)
        for price in (float(q.iloc[t]), base["qqq_prev_close"]):
            cur = js("evaluate", base, price)
            ch = js("changes", base, price)
            for side, f in (("down", 1 - 1e-7), ("up", 1 + 1e-7)):
                c = ch[side]
                if c is None:
                    continue
                found += 1
                e = js("evaluate", base, c["price"] * f)
                assert (e["state"], e["weight"]) == (c["state"], c["weight"])
                assert (e["state"], e["weight"]) != (cur["state"], cur["weight"])
                pe = T.evaluate(base, c["price"] * f)
                assert (pe["state"], pe["weight"]) == (c["state"], c["weight"])
                # 지금 가격과 그 가격 사이에서는 상태가 안 바뀐다
                mid = js("evaluate", base, (price + c["price"]) / 2)
                assert (mid["state"], mid["weight"]) == (cur["state"], cur["weight"])
    assert found > 100


# ── 검증 5: 실시간 끊김 · 멈춤 · 휴장 ───────────
def quotes(t_qqq, qqq=640.0, tqqq=46.5, nq=(26200.0, None), fx=1345.0):
    nq_p, nq_t = nq
    return {"fetched_at": t_qqq / 1000, "quotes": {
        "QQQ": {"price": qqq, "time": t_qqq / 1000},
        "TQQQ": {"price": tqqq, "time": t_qqq / 1000},
        "NQ": {"price": nq_p, "time": (nq_t or t_qqq) / 1000},
        "USDKRW": {"price": fx, "time": t_qqq / 1000}}}


LIVE_NOW = ms(2026, 11, 27, 16, 0)            # 11/27(금) 11:00 ET 장중 (13:00 조기 폐장)


def test_live_ok(state, js):
    v = js("buildView", state, quotes(LIVE_NOW - 20_000), LIVE_NOW)
    assert v["mode"] == "live" and v["live"]["ok"] and v["ref"]["kind"] == "now"
    assert v["qqq"]["price"] == 640.0 and v["card"]["rsi2"] is not None
    py = T.evaluate(state, 640.0)
    assert v["live"]["eval"]["state"] == py["state"] and abs(v["live"]["eval"]["rsi2"] - py["rsi2"]) <= TOL


def test_proxy_failure_never_shows_old_price(state, js):
    v = js("buildView", state, None, LIVE_NOW)
    assert v["mode"] == "live" and not v["proxyOk"]
    assert v["live"] == {"ok": False, "why": "disconnected", "text": "실시간 연결 끊김, 전일 종가 기준만 유효"}
    assert v["qqq"] is None and v["tqqq"] is None and v["ref"] is None
    assert v["card"]["basisIsPrev"] and v["card"]["rsi2"] is None


@pytest.mark.parametrize("t_qqq, last", [
    (ms(2026, 11, 25, 21, 0), "11/26 06:00"),        # 어제 종가 시각 그대로 → 지금 값이 아님
    (LIVE_NOW - 10 * 60_000, "11/28 00:50"),          # 10분째 그대로
])
def test_frozen_quote_shows_stop_and_time(state, js, t_qqq, last):
    v = js("buildView", state, quotes(t_qqq), LIVE_NOW)
    assert not v["live"]["ok"] and v["live"]["why"] == "frozen"
    assert v["live"]["text"].startswith("데이터 멈춤 · 마지막 갱신 " + last)
    assert v["qqq"] is None and v["ref"] is None and v["card"]["basisIsPrev"]


def test_after_close_uses_closing_print(state, js):
    now = ms(2026, 11, 27, 18, 30)
    v = js("buildView", state, quotes(ms(2026, 11, 27, 18, 0)), now)
    assert v["mode"] == "closed" and v["live"]["ok"] and v["live"]["closing"]


def test_thanksgiving_gap_estimate(state, js):
    now = ms(2026, 11, 26, 15, 0)
    nq_t = now - 11 * 60_000
    v = js("buildView", state, quotes(now, nq=(state["nq_prev_settle"] * 1.01, nq_t)), now)
    assert v["mode"] == "gap" and v["reason"] == {"kind": "holiday", "name": "추수감사절"}
    g = v["gap"]
    assert g["ok"] and not g["frozen"]
    assert g["qqqOpen"] == pytest.approx(state["qqq_prev_close"] * 1.01, abs=1e-9)
    assert g["eval"]["state"] == T.evaluate(state, g["qqqOpen"])["state"]
    assert v["ref"]["kind"] == "open" and v["live"] is None


def test_futures_closed_too(state, js):
    now = ms(2026, 11, 26, 20, 0)
    v = js("buildView", state, quotes(now, nq=(26100.0, ms(2026, 11, 25, 20, 55))), now)
    assert not v["gap"]["ok"] and v["gap"]["frozen"]
    assert v["gap"]["text"].startswith("선물도 휴장 · 마지막 값 11/26 05:55")
    v = js("buildView", state, quotes(now, nq=(26300.0, ms(2026, 11, 26, 18, 0))), now)    # 2시간째 그대로
    assert v["gap"]["ok"] and v["gap"]["frozen"]
    assert "선물도 휴장" in v["gap"]["frozenText"] and "11/27 03:00" in v["gap"]["frozenText"]


def test_gap_proxy_failure(state, js):
    now = ms(2026, 11, 26, 15, 0)
    v = js("buildView", state, None, now)
    assert v["mode"] == "gap" and not v["gap"]["ok"] and "연결 끊김" in v["gap"]["text"] and v["ref"] is None


def test_stale_state_is_flagged(state, js):
    now = ms(2026, 12, 1, 15, 0)                     # 11/27·11/30 이 지났는데 as_of 는 11/25
    v = js("buildView", state, quotes(now), now)
    assert v["mode"] == "stale" and v["live"] is None and "card" not in v
    assert "기준 데이터가 멈췄습니다" in v["warnings"][0] and "2026-11-25" in v["warnings"][0]


def _as_of(state, d):
    s = copy.deepcopy(state)
    s["as_of"] = str(d)
    s["calendar"] = U.calendar_block(d)
    return s


def test_weekend_and_premarket(state, js):
    s = _as_of(state, date(2026, 11, 27))
    v = js("buildView", s, quotes(ms(2026, 11, 28, 15, 0)), ms(2026, 11, 28, 15, 0))
    assert v["mode"] == "gap" and v["reason"]["kind"] == "weekend"
    v = js("buildView", s, quotes(ms(2026, 11, 30, 13, 0)), ms(2026, 11, 30, 13, 0))
    assert v["mode"] == "gap" and v["reason"]["kind"] == "premarket"
    v = js("buildView", s, quotes(ms(2026, 11, 30, 15, 0)), ms(2026, 11, 30, 15, 0))
    assert v["mode"] == "live"


def test_dst_aware_et_date(js):
    assert js("etDate", ms(2026, 3, 9, 3, 30)) == "2026-03-08"      # 서머타임 시작 일요일 밤
    assert js("etDate", ms(2026, 11, 27, 4, 30)) == "2026-11-26"
    assert js("fmtKst", ms(2026, 11, 26, 15, 0)) == "11/27 00:00"


def test_js_changes_shade_uses_cents(js):
    """기준선 '올라가면 ⛱️ 그늘' 칸 = 그늘이 켜지는 가장 낮은 센트, 그늘 중 '내려가면' 칸 = 그 1센트 아래 (12/18 기준 824.99 / 824.98)."""
    b = rbase("day", 100, s199=136673.2)
    b["sum_prev_49"] = 676.64 * 49
    b["qqq_prev_close"] = 677.9
    up = js("changes", b, 700.0)["up"]
    assert up["state"] == "shade" and up["price"] == 824.99
    assert T.evaluate(b, up["price"])["state"] == "shade" and T.evaluate(b, 824.98)["state"] == "day"
    bh = dict(b, prev_state="shade", prev_weight=50)
    down = js("changes", bh, 830.0)["down"]
    assert down["state"] == "day" and down["price"] == 824.98


# ── r47 배당락 날짜 · r48 배당락일 기준선 × (1 − D/C) ──
def _days():
    from datetime import date as D, timedelta
    days, d = set(), D(2026, 12, 1)
    while d <= D(2027, 1, 31):
        if d.weekday() < 5 and str(d) not in ("2026-12-25", "2027-01-01", "2027-01-18"):
            days.add(str(d))
        d += timedelta(days=1)
    return days


def test_r47_qqq_div_rule():
    days = _days()
    assert U.rule_ex_date(2026, 12, days) == "2026-12-21"
    divs = {"2026-06-22": 0.813, "2026-09-21": 0.751}
    q = U.qqq_div_for(divs, "2026-12-21", days)
    assert q["amount"] == 0.75143 and q["presumed"] is True and q["adjust"] is True   # 야후 0.751 → 공시 0.75143, 야후 조정 전
    assert U.qqq_div_for(dict(divs, **{"2026-12-21": 0.8}), "2026-12-21", days) == {"date": "2026-12-21", "amount": 0.8, "presumed": False, "adjust": False}
    assert U.qqq_div_for(divs, "2026-12-22", days) is None


def test_r48_div_adjust_js(js):
    """배당락일: 기준 전부 × f · % 와 TQQQ 추정은 배당 전과 같음 · 한 번만 · 675.95 낮 / 675.85 밤(봇과 같음)"""
    C, D = 677.9, 0.75143
    f = 1 - D / C
    st = dict(rbase("night", 0), qqq_prev_close=C, tqqq_prev_close=53.88, sum_prev_49=676.64 * 49, sum_prev_199=686.8 * 199,
              wilder_avg_gain=14.072347097389079, wilder_avg_loss=0.7874607786586056)
    st["qqq_div"] = {"date": "2026-12-21", "amount": D, "presumed": True, "adjust": True}
    a = js("divAdjust", st)
    assert abs(a["qqq_prev_close"] - C * f) < 1e-9 and a["qqq_prev_raw"] == C and a["qqq_div"]["done"] is True
    lv, lr = js("levels", a), js("levels", st)
    for k in ("sma50", "sma200", "shade", "hunt_gold", "hunt_dead", "hunt_exit"):
        if lr.get(k) is not None:
            assert abs(lv[k] - lr[k] * f) < 1e-6, k
    assert round(lv["sma50"], 2) == 675.89
    assert round(lv["sma50"] / a["qqq_prev_close"] * 100 - 100, 2) == -0.19
    assert round(js("tqqqAt", a, lv["sma50"]), 2) == 53.58 == round(js("tqqqAt", st, 676.64), 2)
    assert js("divAdjust", a) == a                                     # 한 번만
    assert js("divAdjust", dict(st, qqq_div=dict(st["qqq_div"], adjust=False))) == dict(st, qqq_div=dict(st["qqq_div"], adjust=False))
    plain = {k: v for k, v in st.items() if k != "qqq_div"}
    assert js("divAdjust", plain) == plain                             # 배당락 아닌 날 그대로
    # 봇 판정(배당조정 계열 = 직접 × f)과 표가 같은 판정
    bot = {**plain, **{k: st[k] * f for k in ("qqq_prev_close", "sum_prev_49", "sum_prev_199", "wilder_avg_gain", "wilder_avg_loss")}}
    for px, want in ((675.95, "day"), (675.85, "night")):
        assert js("evaluate", a, px)["state"] == want == js("evaluate", bot, px)["state"]
        assert T.evaluate(bot, px)["state"] == want                    # 봇 파이썬 엔진도 같은 판정
    assert js("evaluate", st, 675.95)["state"] == "night"             # r47 방식(조정 없음)이었다면 어긋남


def test_r50_div_ratio_js(js):
    """배당락일 비율: 676.72 ÷ 677.90 → 배당 $1.18 · 50일선 경계 약 $675.46. 못 쓰면 추정 그대로"""
    st = dict(rbase("night", 0), qqq_prev_close=677.9, tqqq_prev_close=53.88, sum_prev_49=676.64 * 49, sum_prev_199=686.8 * 199,
              qqq_div={"date": "2026-12-21", "amount": 0.75143, "presumed": True, "adjust": True})
    q = lambda prev, t: {"quotes": {"QQQ": {"price": 678.0, "time": t // 1000, "adj_prev": prev}}}  # noqa: E731
    now, before = ms(2026, 12, 21, 15, 0), ms(2026, 12, 18, 21, 0)
    a = js("divAdjust", st, q(676.72, now))
    assert round(a["qqq_div"]["amount"], 2) == 1.18 and a["qqq_div"]["presumed"] is False
    assert round(js("levels", a)["sma50"], 2) == 675.46
    est = js("divAdjust", st)
    assert est["qqq_div"]["presumed"] is True and round(js("levels", est)["sma50"], 2) == 675.89
    for bad in (q(676.72, before), q(677.9, now), q(670.0, now), q(679.0, now), q(None, now), None):
        assert js("divAdjust", st, bad) == est
    plain = {k: v for k, v in st.items() if k != "qqq_div"}
    assert js("divAdjust", plain, q(676.72, now)) == plain              # 배당락일 아님 → f = 1


def test_r48_bot_self_adjust():
    import pandas as pd
    idx = pd.to_datetime(["2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21"])
    q = pd.Series([670.0, 675.0, 677.9, 676.0], index=idx)
    days = _days()
    out, adj = U.self_adjust(q, {"2026-09-21": 0.751}, days)
    f = 1 - 0.75143 / 677.9
    assert adj["f"] == f and adj["raw_prev"] == 677.9
    assert list(out.round(6)) == [round(670 * f, 6), round(675 * f, 6), round(677.9 * f, 6), 676.0]
    out2, adj2 = U.self_adjust(q, {"2026-09-21": 0.751, "2026-12-21": 0.75143}, days)   # 야후 기록됨 → 그대로(한 번만)
    assert adj2 is None and out2.equals(q)
    # r50: 야후의 조정된 전날 종가 676.72 → 비율로(배당 $1.18), 못 쓰는 값이면 추정으로
    out4, adj4 = U.self_adjust(q, {"2026-09-21": 0.751}, days, {"date": "2026-12-21", "prev": 676.72})
    assert adj4["f"] == 676.72 / 677.9 and round(adj4["amount"], 2) == 1.18 and adj4["presumed"] is False and round(out4.iloc[2], 2) == 676.72
    for bad in ({"date": "2026-12-18", "prev": 676.72}, {"date": "2026-12-21", "prev": 677.9}, {"date": "2026-12-21", "prev": 670.0}, {"date": "2026-12-21", "prev": 679.0}):
        o, a = U.self_adjust(q, {"2026-09-21": 0.751}, days, bad)
        assert a["f"] == f and a["presumed"] is True and o.equals(out)
    out3, adj3 = U.self_adjust(q.iloc[:-1], {"2026-09-21": 0.751}, days)                 # 배당락 아닌 날
    assert adj3 is None


# ── r50: 사냥 한 단계 (TQQQ 100%) — 골든 RSI2 < 15 · 데드 RSI2 < 5 에 시작, RSI2 > 50 에 끝 ──
@pytest.mark.parametrize("prev,w,rsi,golden,expect", [
    ("night", 0, 14, True, ("hunt", 100)),    # 골든 14 → 100%
    ("night", 0, 14, False, ("night", 0)),    # 데드 14 → 현금
    ("night", 0, 4, False, ("hunt", 100)),    # 데드 4 → 100%
    ("night", 0, 15, True, ("night", 0)),     # 미만이어야 시작
    ("night", 0, 5, False, ("night", 0)),
    ("hunt", 100, 30, False, ("hunt", 100)),  # 사냥 중 골든 → 데드로 바뀌어도 유지
    ("hunt", 100, 12, False, ("hunt", 100)),
    ("hunt", 50, 12, False, ("hunt", 100)),   # 옛 값의 사냥 50% 도 한 단계로
    ("hunt", 100, 50, False, ("hunt", 100)),
    ("hunt", 100, 50.1, True, ("night", 0)),
])
def test_r50_one_step_hunt(js, prev, w, rsi, golden, expect):
    assert T.next_state(prev, w, True, rsi, False, golden) == expect
    j = js("nextState", prev, w, True, rsi, False, golden)
    assert (j["state"], j["weight"]) == expect


def test_r50_recover_line_while_hunting(js):
    for shade, want in ((False, ("day", 100)), (True, ("shade", 50))):
        assert T.next_state("hunt", 100, False, 12, shade, False) == want
        j = js("nextState", "hunt", 100, False, 12, shade, False)
        assert (j["state"], j["weight"]) == want


# 2026-12-22 종가 기준 (배당조정 종가, 앱과 같은 값)
B1222 = {"qqq_prev_close": 669.19, "tqqq_prev_close": 52.08, "wilder_avg_gain": 3.829694990694736, "wilder_avg_loss": 4.596517420860245,
         "sum_prev_49": 32957.78460449219, "sum_prev_199": 136572.23418945313, "prev_state": "night", "prev_weight": 0}


def test_r50_1222_table(js):
    """☀️ 672.61 이상 · 🌙 601.03~672.60 · 🏹 601.02 이하 · 상태 밤 (데드크로스)"""
    lv, he = js("levels", B1222), js("huntEdge", B1222)
    assert round(lv["sma50"], 2) == 672.61 and round(he["price"], 2) == 601.02 and he["golden"] is False and he["rsi"] == 5
    py = T.hunt_edge(B1222)
    assert py["golden"] is False and py["rsi"] == 5 and abs(py["price"] - he["price"]) <= TOL
    for px, want in ((672.61, "day"), (672.60, "night"), (601.03, "night"), (601.02, "hunt")):
        assert T.evaluate(B1222, px)["state"] == want == js("evaluate", B1222, px)["state"], px
    c = js("card", B1222, None)
    assert [r["key"] for r in c["rows"]].count("hunt") == 1 and c["huntStart"]["rsi"] == 5
    g = dict(B1222, sum_prev_49=760 * 49)                              # 골든크로스면 RSI2 15 경계
    assert js("huntEdge", g)["rsi"] == 15 == T.hunt_edge(g)["rsi"]


def test_r49_golden_edge(js):
    s49, s199 = 676.64 * 49, 686.8 * 199
    g = T.golden_price(s49, s199)
    assert round(g, 2) == 1350.59                                   # 12/18 기준 약 $1,350
    base = dict(rbase("night", 0), qqq_prev_close=677.9, sum_prev_49=s49, sum_prev_199=s199,
                wilder_avg_gain=14.072347097389079, wilder_avg_loss=0.7874607786586056)
    assert abs(js("goldenPrice", base) - g) < 1e-9 and abs(js("levels", base)["golden"] - g) < 1e-9
    for p, want in ((round(g + 0.01, 2), True), (round(g - 0.01, 2), False), (677.9, False)):
        py = T.evaluate(base, p)
        assert py["golden"] is want and (py["sma50"] > py["sma200"]) is want
        assert js("evaluate", base, p)["golden"] is want
    lv = js("levels", base)
    p12 = (lv["hunt_gold"] + lv["hunt_dead"]) / 2                   # RSI2 5~15 가격, 데드크로스
    assert (T.evaluate(base, p12)["state"], T.evaluate(base, p12)["weight"]) == ("night", 0)
    assert js("evaluate", base, p12)["state"] == "night"
    c = js("card", base, None)
    assert c["huntStart"]["golden"] is False and abs(c["goldenEdge"] - g) < 1e-9


def test_r49_state_fields():
    import pandas as pd
    import numpy as np
    idx = pd.bdate_range("2025-01-01", periods=260)
    q = pd.Series(np.linspace(500, 700, 260)[::-1].copy(), index=idx)   # 내려가는 계열 → 데드크로스
    fr = U.compute(q)
    b = U.base_at(q, fr, len(q) - 1)
    assert b["golden_cross"] is False and b["golden_edge"] == T.golden_price(b["sum_prev_49"], b["sum_prev_199"])
    q2 = pd.Series(np.linspace(500, 700, 260), index=idx)              # 오르는 계열 → 골든
    assert U.base_at(q2, U.compute(q2), len(q2) - 1)["golden_cross"] is True

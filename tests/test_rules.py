"""검증 1 (RSI2 Wilder 알려진 값) · 검증 3 (상태 경계값) · 검증 4 (임계 가격 왕복) — 파이썬 쪽."""
import math

import pytest

import tqhd as T

DAY, NIGHT, HUNT = T.DAY, T.NIGHT, T.HUNT


# ── 검증 1: RSI2 ────────────────────────────────
def test_wilder_rsi2_known_values():
    # 변화: +1, -0.5, +1.5, -1  (손으로 계산한 값)
    rsi, ag, al = T.wilder_rsi2([10, 11, 10.5, 12, 11])
    assert math.isnan(rsi[0]) and math.isnan(rsi[1])
    assert ag[2] == 0.5 and al[2] == 0.25
    assert rsi[2] == pytest.approx(200 / 3, abs=1e-12)          # RS 2   → 66.67
    assert ag[3] == 1.0 and al[3] == 0.125
    assert rsi[3] == pytest.approx(800 / 9, abs=1e-12)          # RS 8   → 88.89
    assert ag[4] == 0.5 and al[4] == 0.5625
    assert rsi[4] == pytest.approx(800 / 17, abs=1e-12)         # RS 8/9 → 47.06


def test_wilder_rsi2_edges():
    rsi, _, _ = T.wilder_rsi2([1, 2, 3, 4])
    assert rsi[2] == 100 and rsi[3] == 100                       # 하락 없음 → 100
    rsi, _, _ = T.wilder_rsi2([4, 3, 2, 1])
    assert rsi[2] == 0 and rsi[3] == 0


def test_wilder_matches_pandas_ewm_after_warmup(prices):
    """독립 구현(pandas ewm, alpha=1/2)과 같은 값인지. 시작값 영향이 사라진 뒤 비교."""
    c = prices["qqq"]
    d = c.diff()
    g = d.clip(lower=0)
    l = (-d).clip(lower=0)
    g.iloc[2] = (g.iloc[1] + g.iloc[2]) / 2
    l.iloc[2] = (l.iloc[1] + l.iloc[2]) / 2
    eg = g.iloc[2:].ewm(alpha=0.5, adjust=False).mean()
    el = l.iloc[2:].ewm(alpha=0.5, adjust=False).mean()
    ref = 100 - 100 / (1 + eg / el)
    rsi, _, _ = T.wilder_rsi2(list(c))
    for i in range(len(c) - 300, len(c)):
        assert rsi[i] == pytest.approx(ref.iloc[i - 2], abs=1e-9)


# ── 검증 3: 경계값 ──────────────────────────────
def base(prev_state=NIGHT, prev_weight=0, ag=1.0, al=1.0, s199=19701.0):
    # 직전 49일 합 4900 → 50일선 닿는 가격 100, 직전 199일 합 19701 → 200일선 닿는 가격 99 (19900 이면 100)
    return {"qqq_prev_close": 100.0, "sum_prev_49": 4900.0, "sum_prev_199": s199,
            "wilder_avg_gain": ag, "wilder_avg_loss": al, "prev_state": prev_state, "prev_weight": prev_weight}


# ① 낮은 초과(>)만. 두 선 다 같거나 아래면 밤.
def test_rule1_both_lines_equal_is_night():
    e = T.evaluate(base(s199=19900.0), 100.0)                    # 50일선 = 200일선 = 종가
    assert e["sma50"] == 100.0 and e["sma200"] == 100.0 and e["night"] and e["state"] == NIGHT
    e = T.evaluate(base(s199=19900.0), 100.000001)               # 둘 다 살짝 위 → 낮
    assert not e["night"] and e["state"] == DAY


def test_rule1_one_equal_other_below_is_night():
    e = T.evaluate(base(), 99.0)                                 # 200일선과 같음, 50일선 아래
    assert e["sma200"] == 99.0 and e["sma50"] > 99.0 and e["night"]
    e = T.evaluate(base(s199=20099.0), 100.0)                    # 50일선과 같음, 200일선 아래
    assert e["sma50"] == 100.0 and e["sma200"] > 100.0 and e["night"]


def test_rule1_one_above_is_day_both_below_is_night():
    b = base()
    e = T.evaluate(b, 100.0)                                     # 50일선과 같음, 200일선은 위(초과) → 낮
    assert e["sma50"] == 100.0 and 100.0 > e["sma200"] and not e["night"]
    assert not T.evaluate(b, 99.5)["night"]                      # 200일선만 위 → 낮
    assert T.evaluate(b, 98.999999)["night"]                     # 둘 다 아래 → 밤
    assert T.is_night(3, 3, 3) and T.is_night(1, 2, 3) and T.is_night(3, 3, 4)
    assert not T.is_night(3.0000001, 3, 3) and not T.is_night(3, 2, 4) and not T.is_night(3, 4, 2)


# ② 비중은 RSI2 가 정한다. <5 → 100, 5~15 → 50(이미 사냥 100% 면 100% 유지), 15~50 → 유지(사냥 중), >50 → 전량 매도.
#    한번 올린 비중은 RSI2 > 50(또는 선 회복)까지 줄이지 않는다 (2026-12-20 소유자 정정).
RULE2 = [
    (DAY, 100, False, 3, (DAY, 100)),
    (DAY, 100, True, 30, (NIGHT, 0)),
    (DAY, 100, True, 14.99, (HUNT, 50)),                         # 밤이 되는 날에도 바로 사냥
    (DAY, 100, True, 4.99, (HUNT, 100)),
    (NIGHT, 0, True, 15, (NIGHT, 0)),                            # 정확히 15 는 진입 아님 (15~50 구간)
    (NIGHT, 0, True, 14.999, (HUNT, 50)),
    (NIGHT, 0, True, 5, (HUNT, 50)),                             # 정확히 5 는 50% (5 미만만 100%)
    (NIGHT, 0, True, 4.999, (HUNT, 100)),
    (HUNT, 50, True, 4.9, (HUNT, 100)),                          # 50% → 5 아래 → 100%
    (HUNT, 100, True, 10, (HUNT, 100)),                          # 100% → 5~15 로 올라옴 → 100% 유지(안 줄임)
    (HUNT, 100, True, 5, (HUNT, 100)),                           # 정확히 5 도 유지
    (HUNT, 100, True, 14.99, (HUNT, 100)),
    (HUNT, 50, True, 10, (HUNT, 50)),                            # 50% → 5~15 → 50% 그대로
    (HUNT, 100, True, 15, (HUNT, 100)),                          # 15~50 → 직전 비중 유지
    (HUNT, 50, True, 15, (HUNT, 50)),
    (HUNT, 100, True, 30, (HUNT, 100)),                          # 시간 제한 없음
    (HUNT, 50, True, 50, (HUNT, 50)),                            # 정확히 50 은 유지
    (HUNT, 100, True, 50, (HUNT, 100)),
    (HUNT, 50, True, 50.01, (NIGHT, 0)),                         # 50 초과 → 전량 매도
    (HUNT, 100, True, 50.01, (NIGHT, 0)),
    (HUNT, 50, False, 80, (DAY, 100)),                           # 사냥 중 선 회복 → 청산 없이 낮
    (HUNT, 100, False, 3, (DAY, 100)),
    (NIGHT, 0, False, 3, (DAY, 100)),
]


@pytest.mark.parametrize("prev, w, night, rsi, expect", RULE2)
def test_rule2_weight_follows_rsi(prev, w, night, rsi, expect):
    assert T.next_state(prev, w, night, rsi) == expect


def test_rule2_one_way_50_100_hold():
    """한 사냥 안에서 50 → 50 → 100 → (RSI2 10·12 로 올라와도) 100 유지 → 15~50 유지 → 50 초과 청산.
    한번 올린 비중은 RSI2 > 50 까지 줄이지 않는다 (2026-12-20 소유자 정정)."""
    s, w, seen = NIGHT, 0, []
    for rsi in (12, 10, 3, 10, 12, 30, 45, 51):
        s, w = T.next_state(s, w, True, rsi)
        seen.append((s, w))
    assert seen == [(HUNT, 50), (HUNT, 50), (HUNT, 100), (HUNT, 100), (HUNT, 100), (HUNT, 100), (HUNT, 100), (NIGHT, 0)]


# ③ 가격은 배당조정(수정주가) 종가
def test_rule3_fetch_uses_adjusted_close(monkeypatch):
    import pandas as pd
    import yfinance as yf
    import update_state as U
    seen = {}

    def fake(symbol, **kw):
        seen.update(kw)
        idx = pd.DatetimeIndex(["2026-11-24", "2026-11-25"])
        return pd.DataFrame({"Close": [1.0, 2.0]}, index=idx)
    monkeypatch.setattr(yf, "download", fake)
    s = U.fetch_daily("QQQ")
    assert seen["auto_adjust"] is True and list(s) == [1.0, 2.0]


# ── 검증 4: 임계 가격 왕복 ──────────────────────
@pytest.mark.parametrize("ag, al", [(1.0, 1.0), (5.37, 8.19), (0.0, 3.0), (4.0, 0.0), (0.01, 9.0)])
@pytest.mark.parametrize("target", [5.0, 15.0, 50.0])
def test_rsi_price_round_trip(ag, al, target):
    p = T.rsi_price(100.0, ag, al, target)
    lo, _, _ = T.rsi_step(100.0, ag, al, p * (1 - 1e-9))
    hi, _, _ = T.rsi_step(100.0, ag, al, p * (1 + 1e-9))
    at, _, _ = T.rsi_step(100.0, ag, al, p)
    assert at == pytest.approx(target, abs=1e-9)
    assert lo < target < hi


def test_cross_price_round_trip():
    b = base(prev_state=DAY, prev_weight=100, ag=3.0, al=1.0)    # RSI 높음 → 사냥 아님
    p50, p200 = T.cross_price(4900.0, 50), T.cross_price(19701.0, 200)
    lower = min(p50, p200)
    assert T.evaluate(b, lower * (1 - 1e-9))["state"] == NIGHT
    assert T.evaluate(b, lower * (1 + 1e-9))["state"] == DAY
    assert T.evaluate(b, lower)["state"] == NIGHT                # 정확히 그 가격 = 선과 같음 → 밤


# ── 2026-12-20 규칙 추가: 🌾 수확 — ☀️ 낮인데 QQQ 종가가 200일선 × 1.20보다 높으면 TQQQ 50%. 아니면 100%. ──
# 직전 199개 합 19880 → 종가 120 이면 200일선 100, 1.2 × 100 = 120 (같음 = 수확 아님). 수확선 = 1.2 × 19880 ÷ 198.8 = 120
HARVEST = T.HARVEST
HV = 19880.0

HARVEST_RULE = [                                                  # (직전, 비중, 밤?, RSI2, 수확?) → 결과
    (DAY, 100, False, 80, True, (HARVEST, 50)),                   # 1. 낮 100% → 선 위 → 수확 50%
    (DAY, 100, False, 80, False, (DAY, 100)),
    (HARVEST, 50, False, 60, False, (DAY, 100)),                  # 3. 수확 → 선 아래 → 낮 100%
    (HARVEST, 50, True, 30, False, (NIGHT, 0)),                   # 4. 수확 → 두 선 아래 → 밤 0%
    (HARVEST, 50, True, 10, False, (HUNT, 50)),                   #    (그날 RSI2 < 15 면 바로 사냥)
    (HARVEST, 50, False, 90, True, (HARVEST, 50)),                # 8. 수확 지속 → 그대로
    (HUNT, 100, False, 3, True, (HARVEST, 50)),                   # 6. 전력 사냥 중 선 회복 + 수확선 위 → 50%
    (HUNT, 50, False, 40, True, (HARVEST, 50)),
    (HUNT, 100, False, 3, False, (DAY, 100)),
    (NIGHT, 0, False, 70, True, (HARVEST, 50)),
]


@pytest.mark.parametrize("prev, w, night, rsi, hv, expect", HARVEST_RULE)
def test_harvest_next_state(prev, w, night, rsi, hv, expect):
    assert T.next_state(prev, w, night, rsi, hv) == expect


def test_harvest_1_day_just_above_line():
    e = T.evaluate(base(DAY, 100, s199=HV), 120.01)
    assert e["harvest"] and (e["state"], e["weight"]) == (HARVEST, 50)


def test_harvest_2_equal_is_day():
    e = T.evaluate(base(DAY, 100, s199=HV), 120.0)
    assert e["sma200"] == 100.0 and not e["harvest"] and (e["state"], e["weight"]) == (DAY, 100)


def test_harvest_3_back_below_is_day():
    e = T.evaluate(base(HARVEST, 50, s199=HV), 119.99)
    assert (e["state"], e["weight"]) == (DAY, 100)


def test_harvest_4_both_lines_in_one_day_is_night():
    e = T.evaluate(base(HARVEST, 50, ag=40.0, al=0.5, s199=HV), 95.0)
    assert e["night"] and e["rsi2"] > 15 and (e["state"], e["weight"]) == (NIGHT, 0)


def test_harvest_6_fullhunt_recovery_above_line():
    e = T.evaluate(base(HUNT, 100, s199=HV), 130.0)
    assert (e["state"], e["weight"]) == (HARVEST, 50)


def test_harvest_7_price_solves_line():
    h = T.harvest_price(HV)
    assert h == pytest.approx(120.0, abs=1e-12)
    b = base(DAY, 100, s199=HV)
    assert T.evaluate(b, 120.0)["state"] == DAY and T.evaluate(b, 120.01)["state"] == HARVEST
    b2 = base(DAY, 100, s199=136673.2)                            # 12/18 직전 199개 합(686.80 × 199) → 수확선 824.99
    assert T.evaluate(b2, 824.98)["state"] == DAY and T.evaluate(b2, 824.99)["state"] == HARVEST


def test_harvest_8_streak_keeps_50_no_extra_change():
    """꾸준히 오르는 가짜 계열: 수확이 여러 날 이어져도 비중은 50 그대로(매일 리밸런싱 없음 = 상태·비중이 안 바뀌면 할 일 없음)."""
    import pandas as pd
    import update_state as U
    idx = pd.bdate_range("2024-01-01", periods=320)
    q = pd.Series([300 * 1.003 ** i for i in range(320)], index=idx)
    f = U.compute(q)
    tail = f.iloc[-30:]
    assert (tail["state"] == HARVEST).all() and (tail["weight"] == 50).all()

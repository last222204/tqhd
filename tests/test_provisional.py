"""빈 마지막 일봉 → meta 정규장 종가로 임시 채우기 · 정식 일봉이 오면 교체 (r51 마무리)."""
import csv
import json
import sys
import types
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

import update_state as U

ROOT = Path(__file__).resolve().parent.parent
UTC = timezone.utc
NOW = datetime(2026, 12, 23, 2, 30, tzinfo=UTC)
D = pd.Timestamp


def ts(*a):
    return pd.Timestamp(datetime(*a, tzinfo=UTC))


def ser(d):
    return pd.Series(list(d.values()), index=pd.DatetimeIndex(list(d)), dtype=float)


def meta(p, t):
    return {"regularMarketPrice": p, "regularMarketTime": t, "fulldayPrice": 1.0, "postMarketPrice": 2.0}


def test_meta_only_after_regular_close():
    w = D("2026-12-22")
    assert U.meta_close(meta(669.19, ts(2026, 12, 22, 21, 0)), w) == 669.19
    assert U.meta_close(meta(669.19, int(ts(2026, 12, 22, 21, 0).timestamp())), w) == 669.19    # 숫자(epoch)로 와도
    assert U.meta_close(meta(669.19, ts(2026, 12, 22, 20, 59, 59)), w) is None                  # 장중(마감 1초 전)
    assert U.meta_close(meta(669.19, ts(2026, 12, 22, 14, 0)), w) is None                       # 프리장
    assert U.meta_close(meta(669.19, ts(2026, 12, 21, 21, 0)), w) is None                       # 전날 값
    assert U.meta_close(meta(669.19, ts(2026, 12, 23, 15, 0)), w) is None                       # 다음 날 장중
    assert U.meta_close({"postMarketPrice": 1.0, "fulldayPrice": 1.0}, w) is None               # 정규장 값이 없으면 안 씀
    assert U.meta_close(None, w) is None and U.meta_close(meta(None, ts(2026, 12, 22, 21, 0)), w) is None


def test_meta_early_close_and_holiday():
    w = D("2026-12-24")                                                                         # 13:00 ET 조기 폐장 = 18:00 UTC
    assert U.meta_close(meta(1.0, ts(2026, 12, 24, 17, 59)), w) is None
    assert U.meta_close(meta(1.0, ts(2026, 12, 24, 18, 0)), w) == 1.0
    assert U.meta_close(meta(1.0, ts(2026, 12, 25, 21, 0)), D("2026-12-25")) is None            # 휴장일


def test_meta_summer_time():
    w = D("2026-07-08")                                                                         # 서머타임 마감 20:00 UTC
    assert U.meta_close(meta(1.0, ts(2026, 7, 8, 19, 59)), w) is None
    assert U.meta_close(meta(1.0, ts(2026, 7, 8, 20, 0)), w) == 1.0


Q = {"2026-12-18": 676.719055, "2026-12-21": 677.98999}
T = {"2026-12-18": 53.880001, "2026-12-21": 54.189999}
OK = ts(2026, 12, 22, 21, 0)


def test_fill_needs_both_confirmed():
    s, w = {"QQQ": ser(Q), "TQQQ": ser(T)}, D("2026-12-22")
    out, mark = U.fill_from_meta(s, w, {"QQQ": meta(669.19, OK), "TQQQ": meta(52.08, OK)}, NOW)
    assert out["QQQ"].loc[w] == 669.19 and out["TQQQ"].loc[w] == 52.08
    assert mark["date"] == "2026-12-22" and mark["prices"] == {"QQQ": 669.19, "TQQQ": 52.08} and mark["filled_at"]
    for bad in ({"QQQ": meta(669.19, OK)}, {"QQQ": meta(669.19, OK), "TQQQ": meta(52.08, ts(2026, 12, 22, 20, 0))}):
        out, mark = U.fill_from_meta(s, w, bad, NOW)
        assert mark is None and w not in out["QQQ"].index and w not in out["TQQQ"].index


def test_fill_leaves_existing_bar_and_never_makes_a_hole():
    w = D("2026-12-22")
    full = {"QQQ": ser(dict(Q, **{"2026-12-22": 669.2})), "TQQQ": ser(dict(T, **{"2026-12-22": 52.1}))}
    out, mark = U.fill_from_meta(full, w, {"QQQ": meta(1.0, OK), "TQQQ": meta(1.0, OK)}, NOW)
    assert mark is None and out["QQQ"].loc[w] == 669.2                                          # 정식 일봉이 있으면 meta 는 안 봄
    hole = {"QQQ": ser(Q).iloc[:1], "TQQQ": ser(T).iloc[:1]}                                    # 12/21 도 비어 있음
    assert U.fill_from_meta(hole, w, {"QQQ": meta(669.19, OK), "TQQQ": meta(52.08, OK)}, NOW)[1] is None


OLD = {"date": "2026-12-22", "source": "야후 meta regularMarketPrice", "prices": {"QQQ": 669.19, "TQQQ": 52.08}, "filled_at": "2026-12-22T22:05:00Z"}


def raw(d):
    return pd.DataFrame({"raw": [a for a, _ in d.values()], "adj": [b for _, b in d.values()]}, index=pd.DatetimeIndex(list(d)))


@pytest.mark.parametrize("official,word", [(669.190002, "같음"), (669.25, "다름")])
def test_official_bar_replaces_and_logs(official, word, tmp_path):
    s = {"QQQ": ser(dict(Q, **{"2026-12-22": official})), "TQQQ": ser(dict(T, **{"2026-12-22": 52.08}))}
    out, left, log = U.settle_provisional(s, [OLD], {}, {}, NOW, D("2026-12-22"))
    assert left == [] and out["QQQ"].loc["2026-12-22"] == official
    assert [(r["symbol"], r["result"]) for r in log] == [("QQQ", word), ("TQQQ", "같음")]
    U.append_log(tmp_path / "l.csv", log)
    U.append_log(tmp_path / "l.csv", [])
    rows = list(csv.DictReader((tmp_path / "l.csv").open(encoding="utf-8")))
    assert len(rows) == 2 and rows[0]["provisional"] == "669.1900"


def test_still_empty_keeps_provisional():
    s = {"QQQ": ser(Q), "TQQQ": ser(T)}
    out, left, log = U.settle_provisional(s, [OLD], {}, {}, NOW, D("2026-12-22"))
    assert left == [OLD] and log == [] and out["QQQ"].loc["2026-12-22"] == 669.19
    # 다음 날 봉은 왔는데 12/22 만 계속 비어 있어도 구멍이 안 생김
    s = {"QQQ": ser(dict(Q, **{"2026-12-23": 670.0})), "TQQQ": ser(dict(T, **{"2026-12-23": 52.3}))}
    out, left, _ = U.settle_provisional(s, [OLD], {}, {}, NOW, D("2026-12-23"))
    assert list(out["QQQ"].index.strftime("%d")) == ["18", "21", "22", "23"] and left == [OLD]


# ── 배당락 ─────────────────────────────────────
def test_kept_provisional_follows_later_dividend():
    """12/18 이 임시인 채로 12/21 배당락(1.181)이 지나감 → 12/18 값도 앞 종가와 같은 비율로. 12/18 자신이 배당락이면 그 몫은 빼고."""
    f = 1 - 1.181 / 677.90
    old = dict(OLD, date="2026-12-18", prices={"QQQ": 677.90})
    s = {"QQQ": ser({"2026-12-17": 667.39 * f, "2026-12-21": 677.99}), "TQQQ": ser(T)}
    r = {"QQQ": raw({"2026-12-17": (667.39, 667.39 * f), "2026-12-21": (677.99, 677.99)})}
    out, _, _ = U.settle_provisional(s, [old], r, {"QQQ": {"2026-12-21": 1.181}}, NOW, D("2026-12-21"))
    assert out["QQQ"].loc["2026-12-18"] == pytest.approx(677.90 * f, abs=1e-9)
    own = dict(OLD, date="2026-12-21", prices={"QQQ": 677.99})
    s = {"QQQ": ser({"2026-12-18": 677.90 * f, "2026-12-22": 669.19}), "TQQQ": ser(T)}
    r = {"QQQ": raw({"2026-12-18": (677.90, 677.90 * f), "2026-12-22": (669.19, 669.19)})}
    out, _, _ = U.settle_provisional(s, [own], r, {"QQQ": {"2026-12-21": 1.181}}, NOW, D("2026-12-22"))
    assert out["QQQ"].loc["2026-12-21"] == pytest.approx(677.99, abs=1e-6)


def test_official_compared_on_raw_price():
    """교체 전에 배당락이 지나 정식 조정 종가가 낮아져 있어도, 비교는 원래 종가끼리."""
    f = 1 - 1.181 / 677.90
    old = dict(OLD, date="2026-12-18", prices={"QQQ": 677.90})
    s = {"QQQ": ser({"2026-12-18": 677.90 * f, "2026-12-21": 677.99}), "TQQQ": ser(T)}
    r = {"QQQ": raw({"2026-12-18": (677.90, 677.90 * f), "2026-12-21": (677.99, 677.99)})}
    out, left, log = U.settle_provisional(s, [old], r, {"QQQ": {"2026-12-21": 1.181}}, NOW, D("2026-12-21"))
    assert log[0]["result"] == "같음" and left == [] and out["QQQ"].loc["2026-12-18"] == pytest.approx(677.90 * f)


@pytest.mark.parametrize("recorded", [True, False])
@pytest.mark.parametrize("applied", [True, False])
def test_filled_ex_date_adjusts_exactly_once(recorded, applied):
    """배당락일을 meta 로 채웠을 때: 야후 배당 기록·조정이 들어온 순서가 어떻든 앞 종가는 딱 한 번만 조정된다."""
    days = {"2026-12-17", "2026-12-18", "2026-12-21"}
    f = 1 - 1.181 / 677.90
    k = f if applied else 1.0
    s = {"QQQ": ser({"2026-12-17": 667.39 * k, "2026-12-18": 677.90 * k}), "TQQQ": ser({"2026-12-18": 53.88})}
    t = ts(2026, 12, 21, 21, 0)
    out, mark = U.fill_from_meta(s, D("2026-12-21"), {"QQQ": meta(677.99, t), "TQQQ": meta(54.19, t)}, NOW)
    assert mark
    divs = {"2026-09-21": 0.751, **({"2026-12-21": 1.181} if recorded else {})}
    pc = {"date": "2026-12-21", "prev": 677.90 * f}
    got, adj = U.self_adjust(out["QQQ"], divs, days, pc, 677.90)
    assert list(got) == pytest.approx([667.39 * f, 677.90 * f, 677.99], abs=1e-6)
    assert (adj is None) == applied


def test_prev_close_rolled_over_is_not_a_ratio():
    q = ser({"2026-12-17": 667.39, "2026-12-18": 677.90, "2026-12-21": 675.00})
    _, adj = U.self_adjust(q, {"2026-09-21": 0.751}, {"2026-12-18", "2026-12-21"}, {"date": "2026-12-21", "prev": 675.00}, 677.90)
    assert adj["presumed"] is True and adj["amount"] == 0.75143


# ── 기록 · 전체 실행 ────────────────────────────
def test_trim_at_hole():
    s = ser({"2026-12-17": 1, "2026-12-18": 2, "2026-12-21": 3, "2026-12-23": 5})
    assert str(U.trim_at_hole(s).index[-1].date()) == "2026-12-21"
    assert len(U.trim_at_hole(s.iloc[:3])) == 3


class FakeYahoo:
    """마지막 날이 null 인 야후. official 을 주면 정식 일봉이 온 상태."""
    def __init__(self, prices, official=None, now_t=ts(2026, 11, 25, 21, 0)):
        self.p, self.official, self.t = prices, official, now_t

    def frame(self, sym):
        if sym not in U.SYMS:
            return pd.DataFrame({"Close": [1300.0]}, index=pd.DatetimeIndex(["2026-11-25"]))
        s = self.p[sym.lower()].dropna().copy()
        s.iloc[-1] = float("nan") if self.official is None else self.official[sym]
        return pd.DataFrame({"Close": s, "Adj Close": s})

    def module(self):
        me = self

        class Tk:
            def __init__(self, sym):
                self.sym, self.dividends, self.info = sym, pd.Series(dtype=float), {}
                last = float(me.p[sym.lower()].iloc[-1]) if sym in U.SYMS else 0
                self.history_metadata = meta(round(last, 2), me.t)

            def history(self, period="5d", **kw):
                return me.frame(self.sym).iloc[-(5 if period == "5d" else 63):]
        return types.SimpleNamespace(download=lambda sym, **k: me.frame(sym), Ticker=Tk)


def test_whole_run_fill_then_replace(tmp_path, monkeypatch):
    p = pd.read_csv(ROOT / "tests" / "fixtures" / "prices_to_2026-11-25.csv", index_col="date", parse_dates=True)

    class Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 26, 2, 30, tzinfo=UTC)
    monkeypatch.setattr(U, "datetime", Now)
    run = lambda y: (monkeypatch.setitem(sys.modules, "yfinance", y.module()), U.main(["--out", str(tmp_path)]))
    load = lambda n: json.loads((tmp_path / n).read_text(encoding="utf-8"))
    hist = lambda: list(csv.DictReader((tmp_path / "history.csv").open(encoding="utf-8")))

    U.append_history(tmp_path / "history.csv", U.compute(p["qqq"].iloc[:-1]), datetime(2026, 11, 25, 2, 0, tzinfo=UTC))
    before = hist()
    run(FakeYahoo(p, now_t=ts(2026, 11, 25, 20, 59)))                          # 마감 전 가격뿐 → 안 채움
    assert load("state.json")["as_of"] == "2026-11-24" and load("state.json")["provisional"] is None
    run(FakeYahoo(p))                                                         # 마감 뒤 → 임시로 채움
    st = load("state.json")
    assert st["as_of"] == "2026-11-25" and st["provisional"][0]["date"] == "2026-11-25"
    assert load("chart.json")["rows"][-1]["provisional"] is True and "provisional" not in load("chart.json")["rows"][-2]
    assert hist()[-1]["source"] == "임시" and hist()[:-1] == before
    run(FakeYahoo(p))                                                         # 다시 돌려도 임시 한 줄 그대로
    assert len(hist()) == len(before) + 1 and load("state.json")["provisional"][0]["filled_at"] == st["provisional"][0]["filled_at"]
    q = round(float(p["qqq"].iloc[-1]), 2)
    run(FakeYahoo(p, {"QQQ": q + 0.5, "TQQQ": round(float(p["tqqq"].iloc[-1]), 2)}))    # 정식 일봉이 다른 값으로 옴
    st = load("state.json")
    assert st["provisional"] is None and st["confirmed"]["close"] == pytest.approx(q + 0.5)
    assert hist()[-1]["source"] == "자동" and float(hist()[-1]["qqq_close"]) == pytest.approx(q + 0.5) and hist()[:-1] == before
    log = list(csv.DictReader((tmp_path / "provisional_log.csv").open(encoding="utf-8")))
    assert [(r["symbol"], r["result"]) for r in log] == [("QQQ", "다름"), ("TQQQ", "같음")]
    run(FakeYahoo(p, {"QQQ": q + 0.5, "TQQQ": 1.0}))                           # 풀린 뒤엔 기록이 더 안 늘어남
    assert len(list(csv.DictReader((tmp_path / "provisional_log.csv").open(encoding="utf-8")))) == 2


# ── 실패 시험 · 각오 카드 ───────────────────────
def test_fail_switch_is_off_by_default_and_before_commit():
    yml = (ROOT / ".github" / "workflows" / "update.yml").read_text(encoding="utf-8").replace("\r\n", "\n")
    sw = yml[yml.index("fail_test:"):yml.index("permissions:")]
    assert "type: boolean" in sw and "default: false" in sw
    assert "if: inputs.fail_test == true" in yml
    assert yml.index("python -m pytest") < yml.index("name: 실패 시험") < yml.index("name: 커밋") < yml.index("name: 실패 표시")
    assert "git reset -q --hard HEAD" in yml


def test_card_numbers_match_current_rule():
    """각오 카드의 숫자 = 지금 규칙으로 다시 계산한 값 (저장된 시세, 2026-12-21 까지로 자름). 규칙을 바꾸고 카드를 안 바꾸면 걸린다."""
    sys.path.insert(0, str(ROOT / "tools"))
    import card_stats
    p = pd.read_csv(ROOT / "data" / "prices.csv", index_col="date", parse_dates=True).loc[:"2026-12-21"]
    s = card_stats.stats(p["qqq"], p["tqqq"])
    js = (ROOT / "assets" / "app.js").read_text(encoding="utf-8")
    d, y = s["dotcom"], s["y2010s"]
    for text in (f"최대 평가손실: {s['dd_2004']['pct']:.0f}% (2004년 이후) / {s['dd_all']['pct']:.0f}% (1999년 포함)",
                 f"연 {y['hold'] - y['rule']:.0f}%p 뒤처졌다(연 {y['rule']:.0f}% 대 {y['hold']:.0f}%)", f"QQQ 최대 하락 {y['qqq_dd']:.0f}%",
                 f"있으면 {d['with']:.0f}%, 없으면 {d['without']:.0f}%", f"닷컴 사냥 {d['n']}번, 승률 {d['win']:.0f}%, 평균 {d['avg']:+.1f}%",
                 f"사냥 승률 {s['hunt']['win']:.0f}% · 평균 {s['hunt']['avg']:+.1f}% · 최악 {s['hunt']['worst']:.0f}%",
                 f"{s['hunt']['n']}번 = 3배 계산 {s['hunt_syn']['n']}번 + TQQQ 실물 {s['hunt_real']['n']}번", f"세 번 다 져서 {s['hunt_by_year'][2006]:.0f}%"):
        assert text in js, text
    assert s["y2006"]["n"] == 3 and s["y2006"]["win"] == 0
    assert min(s["hunt_by_year"], key=s["hunt_by_year"].get) == 2006

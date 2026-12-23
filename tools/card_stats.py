"""각오 카드 숫자 다시 계산 (r51 마무리). 사용: python tools/card_stats.py [--csv data/prices.csv] [--to 2026-12-21]

기준(카드 숫자 전부 같음): 지금 규칙(scripts/tqhd.py) · 배당조정 종가에 판정하고 그 종가에 매매 · 매매비용·세금 빼기 전 ·
2010-02-12 전은 QQQ 하루 수익 × 3 − (0.84% + 이자 2 × 2.1%)/252, 그날부터는 TQQQ 실물 · 비중이 바뀔 때만 매매(그늘 50% 도 매일 안 맞춤).
"""
import argparse
import math
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import update_state as U  # noqa: E402

REAL_FROM = "2010-02-12"   # TQQQ 첫 하루 수익이 나오는 날 (상장 2010-02-11)


def equity(weight, r):
    held, cash, prev, out = 0.0, 1.0, 0.0, []
    for w, x in zip(weight, r):
        held *= 1 + x
        if w != prev:
            e = held + cash
            held, cash, prev = w * e, e - w * e, w
        out.append(held + cash)
    return pd.Series(out, r.index)


def drawdown(e):
    d = e / e.cummax() - 1
    lo = d.idxmin()
    return {"pct": 100 * d.min(), "peak": str(e[:lo].idxmax().date()), "low": str(lo.date())}


def grow(e, a, b):
    before, part = e[e.index < a], e[a:b]
    k = part.iloc[-1] / before.iloc[-1]
    return 100 * (k - 1), 100 * (k ** (252 / len(part)) - 1)


def hunts(state, r):
    out, cur, start = [], None, None
    for i in range(1, len(r)):
        if state.iloc[i - 1] == "hunt":
            if cur is None:
                cur, start = 1.0, r.index[i - 1]
            cur *= 1 + r.iloc[i]
            if state.iloc[i] != "hunt":
                out.append({"start": start, "end": r.index[i], "r": 100 * (cur - 1)})
                cur = None
    return pd.DataFrame(out)


def summary(h):
    return {"n": len(h), "win": 100 * (h.r > 0).mean(), "avg": h.r.mean(), "worst": h.r.min()}


def stats(qqq, tqqq):
    f = U.compute(qqq)
    syn = 3 * qqq.pct_change() - (0.0084 + 2 * 0.021) / 252
    r = tqqq.pct_change(fill_method=None).reindex(qqq.index)
    r = r.where((r.index >= REAL_FROM) & r.notna(), syn).fillna(0.0)
    w = f["weight"].map(lambda x: 0.0 if x is None or math.isnan(x) else x / 100)
    e, no = equity(w, r), equity(w.where(f["state"] != "hunt", 0.0), r)
    hold, h = (1 + r).cumprod(), hunts(f["state"], r)
    real = h.start >= "2010-02-11"
    dot = h[(h.start >= "2000-01-01") & (h.end <= "2002-12-31")]
    years = {y: 100 * ((1 + grow(e, f"{y}-01-01", f"{y}-12-31")[0] / 100) / (1 + grow(no, f"{y}-01-01", f"{y}-12-31")[0] / 100) - 1)
             for y in range(2000, qqq.index[-1].year + 1)}
    q10 = qqq["2010-01-01":"2019-12-31"]
    return {"to": str(qqq.index[-1].date()), "hunt": summary(h), "hunt_syn": summary(h[~real]), "hunt_real": summary(h[real]),
            "dd_2004": drawdown(e["2004-01-01":]), "dd_all": drawdown(e),
            "y2010s": {"rule": grow(e, REAL_FROM, "2019-12-31")[1], "hold": grow(hold, REAL_FROM, "2019-12-31")[1],
                       "qqq_dd": 100 * (q10 / q10.cummax() - 1).min()},
            "dotcom": {"with": grow(e, "2000-01-01", "2002-12-31")[0], "without": grow(no, "2000-01-01", "2002-12-31")[0], **summary(dot)},
            "hunt_by_year": years, "y2006": summary(h[h.start.dt.year == 2006])}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=str(ROOT / "data" / "prices.csv"))
    ap.add_argument("--to", default=None)
    a = ap.parse_args()
    p = pd.read_csv(a.csv, index_col="date", parse_dates=True).loc[:a.to]
    for k, v in stats(p["qqq"], p["tqqq"]).items():
        print(k, {x: round(y, 2) if isinstance(y, float) else y for x, y in v.items()} if isinstance(v, dict) else v)

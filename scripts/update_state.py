"""매일 한 번 (GitHub Actions, 한국시간 07:00): 시세를 받아 data/state.json 을 만들고 data/history.csv 에 한 줄 쌓는다.

사용: python scripts/update_state.py            (data/ 에 씀)
      python scripts/update_state.py --out DIR  (다른 폴더에 씀)
소유자는 아무것도 입력하지 않는다. 기존 history.csv 줄은 고치지 않고 새 날짜만 덧붙인다.
(예외: 임시 종가로 적은 source="임시" 줄은 정식 일봉이 들어오면 그 줄만 바꾼다.)
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tqhd as T  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
HISTORY_START = "1999-01-01"
RECENT_DAYS = 60
CHART_DAYS = 400
HISTORY_COLS = ["date", "qqq_close", "sma50", "sma200", "rsi2", "state", "weight", "recorded_at", "source"]
ET = "America/New_York"


# ── 장 달력 ─────────────────────────────────────
def _cal():
    import pandas_market_calendars as mcal
    return mcal.get_calendar("NYSE")


def schedule(start, end) -> pd.DataFrame:
    """NYSE 거래일별 개장·마감 시각 (UTC). 조기 폐장 반영."""
    return _cal().schedule(start_date=str(start), end_date=str(end))


def holiday_name(d: date) -> str:
    """평일 휴장일의 한국어 이름 (화면 표시용)."""
    m, day, wd = d.month, d.day, d.weekday()
    if m == 1 and day <= 2:
        return "새해 첫날"
    if m == 1 and wd == 0 and 15 <= day <= 21:
        return "마틴 루터 킹 데이"
    if m == 2 and wd == 0 and 15 <= day <= 21:
        return "대통령의 날"
    if m in (3, 4) and wd == 4:
        return "성금요일"
    if m == 5 and wd == 0 and day >= 25:
        return "메모리얼 데이"
    if m == 6 and 18 <= day <= 20:
        return "준틴스"
    if m == 7 and 3 <= day <= 5:
        return "독립기념일"
    if m == 9 and wd == 0 and day <= 7:
        return "노동절"
    if m == 11 and wd == 3 and 22 <= day <= 28:
        return "추수감사절"
    if m == 12 and 24 <= day <= 26:
        return "크리스마스"
    return "임시 휴장"


def calendar_block(as_of: date, days_ahead: int = 40) -> dict:
    """as_of 거래일부터 앞으로의 거래일(개장·마감 UTC)과 평일 휴장일."""
    sch = schedule(as_of, as_of + timedelta(days=days_ahead))
    sessions = [{"date": str(idx.date()),
                 "open_utc": row["market_open"].tz_convert("UTC").isoformat().replace("+00:00", "Z"),
                 "close_utc": row["market_close"].tz_convert("UTC").isoformat().replace("+00:00", "Z")}
                for idx, row in sch.iterrows()]
    open_days = {s["date"] for s in sessions}
    holidays = []
    d = as_of
    while d <= as_of + timedelta(days=days_ahead):
        if d.weekday() < 5 and str(d) not in open_days:
            holidays.append({"date": str(d), "name": holiday_name(d)})
        d += timedelta(days=1)
    return {"sessions": sessions, "holidays": holidays}


def completed_sessions(index: pd.DatetimeIndex, now: datetime) -> pd.DatetimeIndex:
    """마감이 지난 거래일만 (장중에 돌려도 오늘 미완성 막대를 쓰지 않게)."""
    sch = schedule(index[0].date(), now.date() + timedelta(days=1))
    closed = sch.index[sch["market_close"] <= pd.Timestamp(now)]
    return index[index.isin(closed)]


# ── 시세 받기 ───────────────────────────────────
def _close_series(df) -> pd.Series:
    s = df["Close"]
    if isinstance(s, pd.DataFrame):
        s = s.iloc[:, 0]
    s = s.dropna()
    s.index = pd.DatetimeIndex(s.index).tz_localize(None).normalize()
    return s.astype(float)


def last_closed_session(now: datetime, start=None) -> pd.Timestamp:
    """달력상 마감이 지난 마지막 거래일 (자정 Timestamp, tz 없음)."""
    sch = schedule(start or (now.date() - timedelta(days=14)), now.date() + timedelta(days=1))
    closed = sch.index[sch["market_close"] <= pd.Timestamp(now)]
    return pd.Timestamp(closed[-1]).normalize()


def fill_missing_last(s: pd.Series, want: pd.Timestamp, recent: pd.Series | None) -> pd.Series:
    """일봉 끝에 달력상 끝난 마지막 거래일(want)이 없으면, 따로 받은 최근 며칠(recent)에서 그 뒤 날짜만 덧붙인다.
    (2026-12 자동 갱신이 날마다 하루씩 늦게 나온 문제: 러너에서 받은 전체 일봉에 마지막 날이 빠짐 → 짧은 기간으로 다시 받음)
    덧붙이는 건 기존 마지막 날짜 뒤뿐이고, 기존 값은 안 바꾼다."""
    if want in s.index or recent is None or recent.empty:
        return s
    extra = recent[(recent.index > s.index[-1]) & (recent.index <= want)]
    return pd.concat([s, extra]) if len(extra) else s


def fetch_daily(symbol: str, start: str = HISTORY_START, now: datetime | None = None) -> pd.Series:
    import yfinance as yf
    df = yf.download(symbol, start=start, auto_adjust=True, progress=False, threads=False)
    if df is None or df.empty:
        raise RuntimeError(f"{symbol} 일봉을 받지 못했습니다")
    s = _close_series(df)
    if now is not None:
        want = last_closed_session(now)
        if want not in s.index:
            print(f"{symbol}: 일봉 끝 {s.index[-1].date()} · 끝난 거래일 {want.date()} 빠짐 → 최근 5일 다시 받기")
            try:
                r = yf.Ticker(symbol).history(period="5d", interval="1d", auto_adjust=True)
                s = fill_missing_last(s, want, _close_series(r) if r is not None and not r.empty else None)
            except Exception as e:  # noqa: BLE001
                print(f"{symbol}: 다시 받기 실패:", e)
            if want not in s.index:
                print(f"경고: {symbol} {want.date()} 종가가 아직 없음 — 이번 기록은 {s.index[-1].date()} 기준 (다음 실행에서 채움)")
    return s


# ── 빈 마지막 일봉을 meta 종가로 임시 채우기 (r51 마무리) ──────
# 야후 일봉(interval=1d)의 마지막 봉 close 가 몇 시간씩 null 인데 같은 응답의 meta 에는 정규장 종가가 있을 때가 있다(2026-12-22).
# 임시 값은 state.json 의 provisional 에 남기고, 정식 일봉이 오면 그 값으로 바꾼 뒤 provisional_log.csv 에 한 줄 적는다.
SYMS = ("QQQ", "TQQQ")
LOG_COLS = ["date", "symbol", "provisional", "official", "diff", "result", "filled_at", "replaced_at"]


def fetch_meta(symbol: str) -> dict:
    """일봉 chart 응답의 meta."""
    import yfinance as yf
    t = yf.Ticker(symbol)
    t.history(period="5d", interval="1d", auto_adjust=True)
    return t.history_metadata or {}


def meta_close(meta: dict | None, want: pd.Timestamp) -> float | None:
    """meta 의 정규장 가격이 want 거래일의 '종가'일 때만 그 값. regularMarketTime 이 그날(뉴욕) 정규장 마감 시각(조기 폐장 반영) 이후여야 한다.
    regularMarketPrice 만 쓴다 — 프리장·애프터·24시간 가격(fulldayPrice 등)은 안 쓴다."""
    p, t = (meta or {}).get("regularMarketPrice"), (meta or {}).get("regularMarketTime")
    if p is None or t is None or not float(p) > 0:
        return None
    ts = pd.Timestamp(t, unit="s", tz="UTC") if isinstance(t, (int, float)) else pd.Timestamp(t)
    if ts.tzinfo is None:
        return None
    sch = schedule(want.date(), want.date())
    if sch.empty or ts.tz_convert(ET).date() != want.date() or ts < sch["market_close"].iloc[0]:
        return None
    return float(p)


def _prev_session(d: pd.Timestamp) -> pd.Timestamp:
    sch = schedule(d.date() - timedelta(days=14), d.date() - timedelta(days=1))
    return pd.Timestamp(sch.index[-1]).normalize()


def fill_from_meta(series: dict, want: pd.Timestamp, metas: dict, now: datetime) -> tuple[dict, dict | None]:
    """want(끝난 마지막 거래일) 봉이 빠진 종목을 meta 종가로 채운다. QQQ·TQQQ 가 둘 다 want 종가로 확인될 때만(하나라도 아니면 그대로).
    바로 앞 거래일 봉까지 있어야 한다(가운데 구멍은 안 만든다). 돌려주는 값: (종가들, 임시 표시 또는 None)"""
    missing = [k for k in SYMS if want not in series[k].index]
    if not missing:
        return series, None
    vals = {k: meta_close(metas.get(k), want) for k in missing}
    if any(v is None for v in vals.values()) or any(series[k].index[-1] != _prev_session(want) for k in missing):
        return series, None
    out = {k: pd.concat([s, pd.Series([vals[k]], index=[want])]) if k in vals else s for k, s in series.items()}
    return out, {"date": str(want.date()), "source": "야후 meta regularMarketPrice", "prices": vals,
                 "filled_at": now.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")}


def fetch_raw(symbol: str) -> pd.DataFrame:
    """최근 3개월 원래 종가(raw)와 배당조정 종가(adj)."""
    import yfinance as yf
    d = yf.Ticker(symbol).history(period="3mo", interval="1d", auto_adjust=False)
    d = pd.DataFrame({"raw": d["Close"], "adj": d["Adj Close"]}).dropna()
    d.index = pd.DatetimeIndex(d.index).tz_localize(None).normalize()
    return d.astype(float)


def settle_provisional(series: dict, olds: list, raws: dict, divs: dict, now: datetime, want: pd.Timestamp) -> tuple[dict, list, list]:
    """전에 임시로 채운 날들: 정식 일봉이 오면 그대로 정식 값을 쓰고 비교 기록을, 아직도 비어 있으면 임시 값을 이어서 쓴다
    (다음 날 봉만 오고 그날이 계속 비면 이동평균이 하루 밀리기 때문. 그사이 배당락이 있었으면 앞 종가와 같은 비율로 조정).
    돌려주는 값: (종가들, 아직 임시인 목록, 기록 줄)"""
    series, left, log = dict(series), [], []
    stamp = now.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    for o in olds:
        d, still = pd.Timestamp(o["date"]), {}
        for k, v in o["prices"].items():
            r = raws.get(k)
            if d in series[k].index:
                off = float(r["raw"].loc[d]) if r is not None and d in r.index else float(series[k].loc[d])
                diff = round(off - v, 4)
                log.append({"date": o["date"], "symbol": k, "provisional": f"{v:.4f}", "official": f"{off:.4f}", "diff": f"{diff:.4f}",
                            "result": "다름" if abs(diff) >= 0.005 else "같음", "filled_at": o["filled_at"], "replaced_at": stamp})
                continue
            still[k] = v
            f, before = 1.0, None if r is None else r[r.index < d]
            if before is not None and len(before) and want > d:
                f = float(before["adj"].iloc[-1] / before["raw"].iloc[-1])
                if o["date"] in divs.get(k, {}):      # 그날 자체의 배당은 그날 종가에는 안 들어감
                    f /= 1 - divs[k][o["date"]] / float(before["raw"].iloc[-1])
            series[k] = pd.concat([series[k], pd.Series([v * f], index=[d])]).sort_index()
        if still:
            left.append(dict(o, prices=still))
    return series, left, log


def trim_at_hole(s: pd.Series, back: int = 260) -> pd.Series:
    """최근 back 거래일 안에 빠진 거래일이 있으면 그 앞까지만 쓴다 → 틀린 이동평균 대신 화면에 '멈춤' 경고가 뜬다."""
    tail = s.index[-back:]
    days = pd.DatetimeIndex(schedule(tail[0].date(), tail[-1].date()).index).normalize()
    hole = [d for d in days if d not in s.index]
    if hole:
        print(f"경고: {hole[0].date()} 종가가 비어 있음 → 그 앞까지만 씀")
        return s[s.index < hole[0]]
    return s


def append_log(path: Path, rows: list):
    if not rows:
        return
    new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LOG_COLS, lineterminator="\n")
        if new:
            w.writeheader()
        w.writerows(rows)


def nq_at_close(close_utc: pd.Timestamp):
    """그 거래일 현물 마감 시각(=CME 정산 시각)의 NQ=F 가격. 5분봉 → 없으면 일봉 종가."""
    import yfinance as yf
    try:
        df = yf.download("NQ=F", period="10d", interval="5m", auto_adjust=False, progress=False, threads=False)
        c = df["Close"]
        if isinstance(c, pd.DataFrame):
            c = c.iloc[:, 0]
        c = c.dropna()
        idx = pd.DatetimeIndex(c.index)
        idx = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
        c.index = idx
        before = c[c.index < close_utc]                       # 마감 직전 5분봉의 종가 = 마감 시각 가격
        if len(before) and close_utc - before.index[-1] <= pd.Timedelta(minutes=10):
            return float(before.iloc[-1]), close_utc.isoformat().replace("+00:00", "Z"), "5분봉"
    except Exception as e:  # noqa: BLE001
        print("NQ 5분봉 실패:", e)
    s = fetch_daily("NQ=F", start=str((close_utc - pd.Timedelta(days=10)).date()))
    d = close_utc.tz_convert(ET).normalize().tz_localize(None)
    if d in s.index:
        return float(s.loc[d]), close_utc.isoformat().replace("+00:00", "Z"), "일봉 종가"
    return None, None, "없음"


def fetch_fx():
    import yfinance as yf
    df = yf.download("KRW=X", period="10d", interval="1d", auto_adjust=False, progress=False, threads=False)
    c = df["Close"]
    if isinstance(c, pd.DataFrame):
        c = c.iloc[:, 0]
    c = c.dropna()
    return {"price": round(float(c.iloc[-1]), 2), "date": str(pd.Timestamp(c.index[-1]).date())}


# ── 계산 ────────────────────────────────────────
# ── QQQ 배당락 (r47 날짜 · r48 처리): 배당락일 기준선 = 배당조정 종가 기준(그 전 종가 전부 × (1 − D/C)) ──
KNOWN_DIV = {"2026-09-21": 0.75143}   # 야후 금액은 셋째 자리 반올림(0.751) → 운용사 공시 금액


def fetch_divs(symbol: str = "QQQ") -> dict:
    """yfinance 배당 기록 {배당락일: 금액}."""
    import yfinance as yf
    s = yf.Ticker(symbol).dividends
    return {str(pd.Timestamp(d).date()): float(v) for d, v in s.items() if float(v) > 0}


def rule_ex_date(y: int, m: int, open_days: set) -> str | None:
    """QQQ 배당락 날짜 규칙: 3·6·9·12월 셋째 금요일 다음 월요일, 휴장이면 다음 거래일(2021~2026 야후 기록과 같음).
    open_days 는 calendar_block 의 거래일(앞으로 40일) — 그 밖이면 None."""
    first = date(y, m, 1)
    third_fri = first + timedelta(days=(4 - first.weekday()) % 7 + 14)
    d = third_fri + timedelta(days=3)
    for _ in range(7):
        if str(d) in open_days:
            return str(d)
        d += timedelta(days=1)
    return None


def qqq_div_for(divs: dict, session: str, open_days: set) -> dict | None:
    """그날(session)이 QQQ 배당락이면 {date, amount, presumed}. 기록에 그날 값이 있으면 그 값, 없으면 규칙 날짜일 때만 직전 분배금(presumed)."""
    amt = lambda d: KNOWN_DIV.get(d, divs[d])
    if session in divs:   # 야후가 이미 기록 → yfinance auto_adjust 종가에 이미 들어감(adjust False: 화면이 다시 곱하지 않음)
        return {"date": session, "amount": amt(session), "presumed": False, "adjust": False}
    y, m = int(session[:4]), int(session[5:7])
    if m % 3 or rule_ex_date(y, m, open_days) != session:
        return None
    before = sorted(d for d in divs if d < session)
    return {"date": session, "amount": amt(before[-1]), "presumed": True, "from": before[-1], "adjust": True} if before else None


def fetch_prev_close(symbol: str = "QQQ") -> dict | None:
    """야후의 (배당조정된) 전날 종가 {date: 그 값이 속한 거래일(ET), prev}. 배당락일이면 prev ÷ 실제 전날 종가 = f (r50)."""
    import yfinance as yf
    m = yf.Ticker(symbol).info
    prev, t = m.get("regularMarketPreviousClose"), m.get("regularMarketTime")
    if not prev or not t:
        return None
    return {"date": str(pd.Timestamp(t, unit="s", tz="UTC").tz_convert(ET).date()), "prev": float(prev)}


def div_ratio(pc: dict | None, session: str, raw_prev: float) -> float | None:
    """f = 조정된 전날 종가 ÷ 실제 전날 종가. 다른 날 값이거나 0.99 ≤ f < 1 이 아니면 None (= 1 이면 야후가 아직 조정 전)."""
    if not pc or pc["date"] != session or not raw_prev > 0:
        return None
    f = pc["prev"] / raw_prev
    return f if 0.99 <= f < 1 - 2e-5 else None


def self_adjust(qqq: pd.Series, divs: dict, open_days: set, pc: dict | None = None, raw_prev: float | None = None) -> tuple[pd.Series, dict | None]:
    """마지막 끝난 거래일이 배당락인데 야후에 그 배당이 아직 없으면(배당조정이 안 된 종가) 그 전 종가 전부 × f.
    f = 야후의 조정된 전날 종가 ÷ 실제 전날 종가(pc, r50). 못 쓰면 예전처럼 1 − 직전 분배금/C (추정).
    C = 전일 종가(배당락 직전 날은 그 뒤 배당이 없어 원래 종가). 야후에 있으면 이미 조정돼 있어서 그대로(한 번만).
    raw_prev(원래 전일 종가)를 주면 추측하지 않고 실제로 조정됐는지를 본다: 조정됐으면 그대로, 배당 기록만 있고 조정 전이면 직접 조정
    (마지막 봉이 비어 있는 동안 배당 기록과 조정이 따로 들어오는 경우 — 두 번 빼거나 안 빼는 일 방지)."""
    if len(qqq) < 2:
        return qqq, None
    ex = str(qqq.index[-1].date())
    q = qqq_div_for(divs, ex, open_days | {ex})
    if not q:
        return qqq, None
    C = float(qqq.iloc[-2])
    done = C / raw_prev < 1 - 2e-5 if raw_prev else not q.get("adjust")
    if done:
        return qqq, None
    if pc and abs(pc["prev"] - float(qqq.iloc[-1])) < 0.005:   # '전날 종가'가 벌써 이날 종가로 넘어간 값이면 비율로 못 씀
        pc = None
    f = div_ratio(pc, ex, C)
    if f:
        q = dict(q, amount=C * (1 - f), presumed=False, by="ratio")
    else:
        f = 1 - q["amount"] / C
    out = qqq.copy()
    out.iloc[:-1] = out.iloc[:-1] * f
    return out, dict(q, f=f, raw_prev=C)


def compute(closes: pd.Series) -> pd.DataFrame:
    """전체 기간의 이동평균·RSI2·상태. 장중 계산과 같은 공식을 쓴다."""
    c = closes.to_numpy(dtype=float)
    n = len(c)
    rsi, ag, al = T.wilder_rsi2(list(c))
    sma50 = [math.nan] * n
    sma200 = [math.nan] * n
    for i in range(n):                       # 장중과 똑같이: (직전 n-1일 합 + 오늘) / n
        if i >= T.FAST - 1:
            sma50[i] = T.live_sma(sum(c[i - T.FAST + 1:i]), T.FAST, c[i])
        if i >= T.SLOW - 1:
            sma200[i] = T.live_sma(sum(c[i - T.SLOW + 1:i]), T.SLOW, c[i])
    state, weight = [None] * n, [None] * n
    prev_s, prev_w = None, 0
    for i in range(n):
        if math.isnan(sma200[i]) or math.isnan(rsi[i]):
            continue
        s, w = T.next_state(prev_s, prev_w, T.is_night(c[i], sma50[i], sma200[i]), rsi[i], T.is_shade(c[i], sma200[i]),
                            T.is_golden(sma50[i], sma200[i]))
        state[i], weight[i] = s, w
        prev_s, prev_w = s, w
    return pd.DataFrame({"close": c, "sma50": sma50, "sma200": sma200, "rsi2": rsi,
                         "avg_gain": ag, "avg_loss": al, "state": state, "weight": weight}, index=closes.index)


def base_at(closes: pd.Series, frame: pd.DataFrame, i: int) -> dict:
    """i 번째 거래일 종가까지의 누적값 = 다음 거래일 장중 계산의 재료."""
    c = closes.to_numpy(dtype=float)
    return {
        "qqq_prev_close": float(c[i]),
        "sum_prev_49": float(sum(c[i - T.FAST + 2:i + 1])),
        "sum_prev_199": float(sum(c[i - T.SLOW + 2:i + 1])),
        "wilder_avg_gain": float(frame["avg_gain"].iloc[i]),
        "wilder_avg_loss": float(frame["avg_loss"].iloc[i]),
        "prev_state": frame["state"].iloc[i],
        "prev_weight": int(frame["weight"].iloc[i]),
        # r49: 그 종가 기준 골든크로스(50일선 > 200일선) · 다음 거래일 골든크로스 경계 가격
        "golden_cross": bool(frame["sma50"].iloc[i] > frame["sma200"].iloc[i]),
        "golden_edge": float(T.golden_price(sum(c[i - T.FAST + 2:i + 1]), sum(c[i - T.SLOW + 2:i + 1]))),
    }


def night_ratio(frame: pd.DataFrame) -> dict:
    st = frame["state"].dropna()
    out = {}
    for k, n in (("1m", 21), ("3m", 63), ("12m", 252)):
        tail = st.iloc[-n:]
        out[k] = round(float((~tail.isin([T.DAY, T.SHADE])).mean()) * 100, 1)   # 그늘(낮 50%)은 밤이 아님
    return out


def _r(x, k=6):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), k)


def build_state(qqq: pd.Series, tqqq: pd.Series, now: datetime, nq=None, fx=None) -> tuple[dict, pd.DataFrame]:
    qqq = qqq.loc[completed_sessions(qqq.index, now)]
    tqqq = tqqq.loc[tqqq.index.isin(qqq.index)]
    frame = compute(qqq)
    i = len(qqq) - 1
    as_of = qqq.index[i].date()
    sch = schedule(as_of, as_of)
    close_utc = sch["market_close"].iloc[0].tz_convert("UTC")
    base = base_at(qqq, frame, i)
    last = frame.iloc[i]
    nq_price, nq_time, nq_src = nq if nq else (None, None, "없음")
    state = {
        "version": 1,
        "generated_at": now.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "as_of": str(as_of),
        "as_of_close_utc": close_utc.isoformat().replace("+00:00", "Z"),
        "price_basis": "배당조정 종가 (yfinance auto_adjust)",
        **base,
        "tqqq_prev_close": float(tqqq.loc[qqq.index[i]]) if qqq.index[i] in tqqq.index else None,
        "nq_prev_settle": nq_price,
        "nq_prev_settle_time": nq_time,
        "nq_prev_settle_source": nq_src,
        "confirmed": {"date": str(as_of), "close": _r(last["close"]), "sma50": _r(last["sma50"]),
                      "sma200": _r(last["sma200"]), "rsi2": _r(last["rsi2"]),
                      "state": last["state"], "weight": int(last["weight"])},
        "hunt_start": T.hunt_edge(base),   # r50: 다음 거래일 🏹 사냥 시작 경계 하나 (골든 RSI2 15 · 데드 RSI2 5)
        "usdkrw": fx,
        "night_ratio": night_ratio(frame),
        "recent": [{"date": str(d.date()), "close": _r(r["close"], 4), "rsi2": _r(r["rsi2"], 2),
                    "state": r["state"], "weight": int(r["weight"])}
                   for d, r in frame.iloc[-RECENT_DAYS:].iterrows()],
        "calendar": calendar_block(as_of),
        "params": {"fast": T.FAST, "slow": T.SLOW, "hunt_gold": T.HUNT_GOLD,
                   "hunt_dead": T.HUNT_DEAD, "hunt_weight": 100, "hunt_exit": T.HUNT_EXIT, "shade_k": T.SHADE_K},
    }
    return state, frame


def append_history(path: Path, frame: pd.DataFrame, now: datetime, backfill: int = RECENT_DAYS, provisional: bool = False) -> int:
    """새 날짜만 덧붙인다. 파일이 없으면 최근 backfill 일을 '역산'으로 채워 시작한다.
    provisional(임시 종가가 섞임)이면 source 를 '임시'로 적고, 임시가 다 풀리면 '임시' 줄만 정식 값으로 바꾼다."""
    rows = []
    stamp = now.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    if path.exists():
        with path.open(encoding="utf-8", newline="") as f:
            old = list(csv.DictReader(f))
        if not provisional and any(r["source"] == "임시" for r in old):
            keep = [r for r in old if r["source"] != "임시"]
            with path.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=HISTORY_COLS, lineterminator="\n")
                w.writeheader()
                w.writerows(keep)
            old = keep                                          # 아래에서 그 날짜들을 다시 덧붙임(임시 줄은 늘 맨 끝)
        have = {r["date"] for r in old}
        todo = frame[[str(d.date()) not in have and str(d.date()) > max(have, default="") for d in frame.index]]
        todo = todo.dropna(subset=["state"])
        source = "임시" if provisional else "자동"
    else:
        todo = frame.dropna(subset=["state"]).iloc[-backfill:]
        source = "역산"
    for d, r in todo.iterrows():
        rows.append({"date": str(d.date()), "qqq_close": f"{r['close']:.4f}", "sma50": f"{r['sma50']:.4f}",
                     "sma200": f"{r['sma200']:.4f}", "rsi2": f"{r['rsi2']:.2f}", "state": r["state"],
                     "weight": int(r["weight"]), "recorded_at": stamp, "source": source})
    new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=HISTORY_COLS, lineterminator="\n")
        if new:
            w.writeheader()
        w.writerows(rows)
    return len(rows)


def recent_from_history(path: Path, n: int = RECENT_DAYS) -> list:
    """화면의 60일 띠 = history.csv 에 자동으로 쌓인 마지막 n 줄 (그날 기록된 그대로)."""
    with path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))[-n:]
    return [{"date": r["date"], "close": float(r["qqq_close"]), "rsi2": float(r["rsi2"]),
             "state": r["state"], "weight": int(r["weight"]), "source": r["source"]} for r in rows]


def chart_rows(frame: pd.DataFrame, tqqq: pd.Series, n: int = CHART_DAYS) -> list:
    """차트용 최근 n 거래일. compute() 결과(배당조정 종가·50/200 단순이평·Wilder RSI2·상태)를 그대로 옮긴다."""
    f = frame.dropna(subset=["state"]).iloc[-n:]
    rows = []
    for d, r in f.iterrows():
        t = tqqq.get(d) if tqqq is not None else None
        rows.append({"date": str(d.date()), "qqq": _r(r["close"], 4),
                     "tqqq": None if t is None or pd.isna(t) else round(float(t), 4),
                     "sma50": _r(r["sma50"], 4), "sma200": _r(r["sma200"], 4), "rsi2": _r(r["rsi2"], 4),
                     "state": r["state"], "weight": int(r["weight"])})
    return rows


def write_chart(path: Path, frame: pd.DataFrame, tqqq: pd.Series, as_of: str, provisional: tuple = ()):
    body = {"as_of": as_of, "rows": [dict(r, provisional=True) if r["date"] in provisional else r for r in chart_rows(frame, tqqq)]}
    path.write_text(json.dumps(body, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")


def write_prices(path: Path, qqq: pd.Series, tqqq: pd.Series):
    """오프라인 검증(교차 검증 60일)용 일봉 사본."""
    df = pd.DataFrame({"qqq": qqq, "tqqq": tqqq})
    df.index.name = "date"
    df.to_csv(path, float_format="%.6f", lineterminator="\n")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "data"))
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    qqq = fetch_daily("QQQ", now=now)
    tqqq = fetch_daily("TQQQ", start="2010-01-01", now=now)
    try:
        divs = fetch_divs("QQQ")
    except Exception as e:  # noqa: BLE001
        print("배당 실패:", e)
        divs = {}
    # 전에 임시로 채운 날 정리 → 마지막 거래일이 비었으면 meta 종가로 임시 채움
    want, series = last_closed_session(now), {"QQQ": qqq, "TQQQ": tqqq}
    try:
        olds = json.loads((out / "state.json").read_text(encoding="utf-8")).get("provisional") or []
    except (OSError, ValueError):
        olds = []
    prov, log = [], []
    if olds:
        raws = {k: fetch_raw(k) for k in SYMS}
        tdivs = fetch_divs("TQQQ")
        series, prov, log = settle_provisional(series, olds, raws, {"QQQ": divs, "TQQQ": tdivs}, now, want)
        for r in log:
            print(f"임시 종가 교체 {r['date']} {r['symbol']}: {r['provisional']} → {r['official']} ({r['result']})")
    missing = [k for k in SYMS if want not in series[k].index]
    if missing:
        metas = {}
        for k in missing:
            try:
                metas[k] = fetch_meta(k)
            except Exception as e:  # noqa: BLE001
                print(f"{k} meta 실패:", e)
        series, mark = fill_from_meta(series, want, metas, now)
        if mark:
            prov.append(mark)
            print(f"임시 종가 {mark['date']}: {mark['prices']} (정식 일봉이 오면 교체)")
        else:
            print(f"meta 로도 {want.date()} 종가를 확인 못 함 → 채우지 않음")
    qqq, tqqq = trim_at_hole(series["QQQ"]), series["TQQQ"]
    qqq_done = qqq.loc[completed_sessions(qqq.index, now)]
    as_of = qqq_done.index[-1].date()
    close_utc = schedule(as_of, as_of)["market_close"].iloc[0].tz_convert("UTC")
    try:
        nq = nq_at_close(close_utc)
    except Exception as e:  # noqa: BLE001
        print("NQ 실패:", e)
        nq = None
    try:
        fx = fetch_fx()
    except Exception as e:  # noqa: BLE001
        print("환율 실패:", e)
        fx = None
    # r48: 방금 끝난 거래일이 배당락인데 야후 배당조정 전이면 봇이 직접 조정(배당조정 종가 기준 판정)
    done_days = {str(d.date()) for d in qqq_done.index[-30:]}
    need, pc = qqq_div_for(divs, str(as_of), done_days | {str(as_of)}), None
    raw_prev = None
    if need:
        try:
            raw_prev = float(fetch_raw("QQQ")["raw"].loc[qqq_done.index[-2]])
        except Exception as e:  # noqa: BLE001
            print("원래 전날 종가 실패:", e)
        try:
            pc = fetch_prev_close("QQQ")
        except Exception as e:  # noqa: BLE001
            print("전날 종가(배당 비율) 실패 → 추정:", e)
    qqq_done2, adj = self_adjust(qqq_done, divs, done_days, pc, raw_prev)
    if adj:
        print(f"배당락 {adj['date']} 야후 조정 전 → 그 전 종가 × {adj['f']:.6f} (배당 ${adj['amount']:.3f}{' 추정' if adj['presumed'] else ''} · 전일 종가 ${adj['raw_prev']:.2f})")
        qqq = pd.concat([qqq_done2, qqq.loc[~qqq.index.isin(qqq_done2.index)]])
        qqq_done = qqq_done2
    state, frame = build_state(qqq, tqqq, now, nq, fx)
    state["qqq_div_self_adjusted"] = adj
    state["provisional"] = prov or None   # 임시 종가(정식 일봉 전). 있으면 [{date, source, prices, filled_at}]
    ses = [x["date"] for x in state["calendar"]["sessions"]]
    nxt = next((d for d in ses if d > state["as_of"]), None)
    state["qqq_div"] = qqq_div_for(divs, nxt, set(ses)) if nxt else None   # 다음 거래일(05:58 판단하는 날)이 배당락이면
    added = append_history(out / "history.csv", frame, now, provisional=bool(prov))
    append_log(out / "provisional_log.csv", log)
    state["recent"] = recent_from_history(out / "history.csv")
    (out / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    write_prices(out / "prices.csv", qqq_done, tqqq.loc[tqqq.index.isin(qqq_done.index)])
    write_chart(out / "chart.json", frame, tqqq, state["as_of"], tuple(o["date"] for o in prov))
    c = state["confirmed"]
    print(f"기준 {state['as_of']} · {c['state']} {c['weight']}% · RSI2 {c['rsi2']:.2f} · "
          f"history +{added}줄 · NQ {state['nq_prev_settle']} ({state['nq_prev_settle_source']})")


if __name__ == "__main__":
    main()

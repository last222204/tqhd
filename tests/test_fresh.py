"""맨 위 경고 "자료가 ○/○에 멈춤" (r51). 고정 state = 2026-11-25 종가 (11/26 추수감사절 휴장, 11/27 조기 폐장 18:00 UTC)."""
import copy
import json
from pathlib import Path

import pytest

from test_ui import ms, ui  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
FAIL = {"ok": False, "at": "2026-11-28T03:00:00Z", "as_of": "2026-11-25"}


def line(ui, state, now, status=None):  # noqa: F811
    return ui(f"(function(){{var v=TQHD.buildView({json.dumps(state)},null,{now},{json.dumps(status)});"
              f"return {{f: TQHD_UI.freshLine(v), t: TQHD_UI.todayLine(v).text}};}})()")


def test_holiday_is_not_late(ui, state):  # noqa: F811
    for now in (ms(2026, 11, 26, 15, 0), ms(2026, 11, 27, 13, 0), ms(2026, 11, 27, 17, 0)):   # 휴장일 · 다음 거래일 개장 전 · 장중
        assert line(ui, state, now)["f"] is None


def test_late_after_grace(ui, state):  # noqa: F811
    assert line(ui, state, ms(2026, 11, 28, 0, 59))["f"] is None           # 11/27 마감 뒤 7시간 안: 봇이 돌기 전
    r = line(ui, state, ms(2026, 11, 28, 1, 0))
    assert r["f"]["kind"] == "stop" and r["f"]["text"] == "자료가 11/25에 멈춤, 판단에 쓰지 마"
    assert r["t"] == "데이터 멈춤 · 판단 보류"
    assert line(ui, state, ms(2026, 11, 29, 12, 0))["f"]["kind"] == "stop"   # 주말에도 계속
    assert line(ui, state, ms(2027, 3, 1, 12, 0))["f"]["kind"] == "stop"     # 달력이 끝난 뒤에도


def test_failed_run_warns_at_once(ui, state):  # noqa: F811
    now = ms(2026, 11, 27, 20, 0)
    f = dict(FAIL, at="2026-11-27T19:30:00Z")
    r = line(ui, state, now, f)["f"]
    assert r["kind"] == "stop" and r["sub"] == "자동 갱신 실패"
    assert line(ui, state, now, {"ok": True})["f"] is None
    s = copy.deepcopy(state)
    s["generated_at"] = "2026-11-27T19:45:00Z"                              # 실패한 뒤 새로 만든 자료
    assert line(ui, s, now, f)["f"] is None


def test_failed_but_data_complete_is_soft(ui, state):  # noqa: F811
    f = dict(FAIL, at="2026-11-26T15:00:00Z")
    r = line(ui, state, ms(2026, 11, 26, 16, 0), f)["f"]
    assert r["kind"] == "soft" and "11/25까지 정상" in r["text"]


def test_status_file_and_workflow():
    assert isinstance(json.loads((ROOT / "data" / "status.json").read_text(encoding="utf-8"))["ok"], bool)
    yml = next((ROOT / ".github" / "workflows").glob("*.yml")).read_text(encoding="utf-8")
    assert "if: failure() || cancelled()" in yml and "data/chart.json data/status.json" in yml

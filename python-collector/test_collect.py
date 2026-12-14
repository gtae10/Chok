"""collect.py 자가점검 - 실행: python test_collect.py"""
import datetime
import os

import numpy as np
import pandas as pd

import experiment_dart_events
from collect import KST, compute_issuance, confirmed_until, fill_missing_ohl, needs_full_refetch, tag_event, update_dart_events


def frame(code, marcap):
    d = pd.bdate_range("2025-01-01", periods=len(marcap))
    return pd.DataFrame({"Date": d, "Code": code, "Marcap": marcap, "ChangesRatio": 0.0})


if __name__ == "__main__":
    # 시세: 이력 없음·종가 불일치(수정주가 기준 변경)면 5년치 다시, 같거나 저장 안 된 날만 있으면 최근분만 (D27)
    closes = pd.Series([100, 102], index=pd.to_datetime(["2026-12-10", "2026-12-11"]))
    d10, d11 = datetime.date(2026, 12, 10), datetime.date(2026, 12, 11)
    assert needs_full_refetch(closes, {})
    assert not needs_full_refetch(closes, {d10: 100, d11: 102})
    assert not needs_full_refetch(closes, {d10: 100})          # 12-11은 아직 저장 전
    assert needs_full_refetch(closes, {d10: 50, d11: 102})     # 분할 등으로 과거 종가가 달라짐
    halted = fill_missing_ohl(pd.DataFrame({"Open": [0, 10, np.nan], "High": [0, 12, 11], "Low": [0, 9, 9],
                                            "Close": [918, 11, 10], "Volume": [0, 5, np.nan]}))
    assert halted["Low"].tolist() == [918, 9, 9] and halted["Open"].tolist() == [918, 10, 10]   # 정지일·빈 칸은 종가
    assert halted["Volume"].tolist() == [0, 5, 0]

    # DART 태그 묶음: 정정·자회사 공시 제외, 소각은 취득과 묶고 EB는 희석 쪽 (PROJECT_PLAN D21)
    assert tag_event("주요사항보고서(자기주식취득결정)") == "buyback"
    assert tag_event("주식소각결정") == "buyback"
    assert tag_event("주요사항보고서(교환사채권발행결정)") == "dilution"
    assert tag_event("주요사항보고서(유상증자결정)") == "dilution"
    assert tag_event("[기재정정]주요사항보고서(유상증자결정)") is None
    assert tag_event("주요사항보고서(자회사의 주요경영사항)(유상증자결정)") is None
    assert tag_event("현금ㆍ현물배당결정") is None

    # 키가 없으면 SystemExit로 죽지 않고 경고 후 0 (DB·네트워크 호출 없음)
    os.environ.pop("DART_API_KEY", None)
    experiment_dart_events.PROPS = "no-such-file"
    assert update_dart_events(["005930"]) == 0

    # 순발행: 가격 그대로 시총 +10% = 증자 / 액면분할은 시총·수정종가가 연속이라 0 / 이력 252영업일 미만 제외
    issued = frame("A", np.r_[np.full(150, 100.0), np.full(150, 110.0)])
    split = frame("B", np.full(300, 100.0))
    short = frame("C", np.full(100, 100.0))
    got = compute_issuance(pd.concat([issued, split, short]), {"A", "B", "C"})
    assert abs(got["A"] - np.log(1.1)) < 1e-9, got
    assert abs(got["B"]) < 1e-9, got
    assert "C" not in got, got

    # 확정 종가: 16시 전 수집이면 오늘 행 제외, 16시 이후면 포함. UTC 시각이 들어와도 한국 시각으로 판단
    at = lambda h, m=0: datetime.datetime(2026, 9, 30, h, m, tzinfo=KST)
    assert confirmed_until(at(12)) == pd.Timestamp("2026-09-30")          # 장중: 9/29까지
    assert confirmed_until(at(15, 59)) == pd.Timestamp("2026-09-30")
    assert confirmed_until(at(16)) == pd.Timestamp("2026-10-01")          # 마감 뒤: 9/30 포함
    utc_noon = datetime.datetime(2026, 9, 30, 3, 0, tzinfo=datetime.timezone.utc)  # = KST 12:00
    assert confirmed_until(utc_noon.astimezone(KST)) == pd.Timestamp("2026-09-30")

    # 장중 StockListing 시총이 0이면 목록 순서 대신 DB의 직전 시총 상위를 쓴다 (DB 쓰기는 가짜로 막음)
    import collect
    collect.fdr.StockListing = lambda m: pd.DataFrame({"Code": ["000120", "001040"], "Name": ["a", "b"], "Marcap": [0, 0]})
    collect.last_top_n_stocks = lambda n: [{"ticker": "005930", "name": "삼성전자", "market": "KOSPI", "market_cap": 1}]
    collect.upsert_stock = lambda *a: None
    assert [s["ticker"] for s in collect.get_top_n_stocks(2)] == ["005930"]
    print("collect self-check passed")

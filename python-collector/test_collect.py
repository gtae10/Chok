"""collect.py 자가점검 - 실행: python test_collect.py"""
import datetime
import os

import numpy as np
import pandas as pd

import experiment_dart_events
import krx_openapi
from collect import KST, backfill_rows, compute_issuance, confirmed_until, price_days, tag_event, update_dart_events


def frame(code, marcap):
    d = pd.bdate_range("2025-01-01", periods=len(marcap))
    return pd.DataFrame({"Date": d, "Code": code, "Marcap": marcap, "ChangesRatio": 0.0})


if __name__ == "__main__":
    # Open API 행: 체결 없는 날 0인 시가/고가/저가는 종가로, 종가 없는 행은 버림 (D38)
    got = krx_openapi.parse([
        {"ISU_CD": "005930", "ISU_NM": "삼성전자", "TDD_CLSPRC": "171700", "TDD_OPNPRC": "174500", "TDD_HGPRC": "176400",
         "TDD_LWPRC": "169400", "ACC_TRDVOL": "20942419", "MKTCAP": "1003806036993600"},
        {"ISU_CD": "000001", "TDD_CLSPRC": "918", "TDD_OPNPRC": "0", "TDD_HGPRC": "0", "TDD_LWPRC": "0", "ACC_TRDVOL": "0", "MKTCAP": "1"},
        {"ISU_CD": "000002", "TDD_CLSPRC": "-", "MKTCAP": "1"},
    ], "KOSPI")
    assert [r["ticker"] for r in got] == ["005930", "000001"], got
    assert got[0]["close"] == 171700 and got[0]["market_cap"] == 1003806036993600 and got[0]["market"] == "KOSPI"
    assert (got[1]["open"], got[1]["high"], got[1]["low"], got[1]["volume"]) == (918, 918, 918, 0)

    # 받을 날짜: 마지막 저장일 다음 평일부터 확정일 전날까지, 너무 오래됐으면 최근 30일만
    d = datetime.date
    assert price_days(d(2026, 12, 11), pd.Timestamp("2026-12-17")) == [d(2026, 12, 14), d(2026, 12, 15), d(2026, 12, 16)]
    assert price_days(d(2026, 12, 16), pd.Timestamp("2026-12-17")) == []
    assert price_days(d(2026, 1, 1), pd.Timestamp("2026-12-17"))[0] == d(2026, 11, 17)
    assert price_days(None, pd.Timestamp("2026-12-17"))[-1] == d(2026, 12, 16)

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

    # 새 종목 과거 시세: since 이후 · 대상 종목 · DB에 없는 날만, 결측·거래정지(종가 0) 행은 뺀다
    mc = pd.DataFrame({"Date": pd.to_datetime(["2026-01-02", "2026-06-01", "2026-06-02", "2026-06-03", "2026-06-01"]),
                       "Code": ["N", "N", "N", "N", "X"], "Open": [1, 10, 11, np.nan, 5], "High": [1, 12, 12, 1, 5],
                       "Low": [1, 9, 10, 1, 5], "Close": [1, 11, 0, 1, 5], "Volume": [1, 100, 0, 1, 5]})
    got = backfill_rows(mc, {"N"}, existing=set(), since=d(2026, 3, 1))
    assert got == [{"ticker": "N", "date": "2026-06-01", "open": 10, "high": 12, "low": 9, "close": 11, "volume": 100}], got
    assert backfill_rows(mc, {"N"}, existing={("N", d(2026, 6, 1))}, since=d(2026, 3, 1)) == []

    # 확정 종가: 16시 전 수집이면 오늘 행 제외, 16시 이후면 포함. UTC 시각이 들어와도 한국 시각으로 판단
    at = lambda h, m=0: datetime.datetime(2026, 9, 30, h, m, tzinfo=KST)
    assert confirmed_until(at(12)) == pd.Timestamp("2026-09-30")          # 장중: 9/29까지
    assert confirmed_until(at(15, 59)) == pd.Timestamp("2026-09-30")
    assert confirmed_until(at(16)) == pd.Timestamp("2026-10-01")          # 마감 뒤: 9/30 포함
    utc_noon = datetime.datetime(2026, 9, 30, 3, 0, tzinfo=datetime.timezone.utc)  # = KST 12:00
    assert confirmed_until(utc_noon.astimezone(KST)) == pd.Timestamp("2026-09-30")

    # 시총 상위: 새로 받은 날 행이 있으면 시총순, 없으면 DB의 직전 시총 상위 (DB 쓰기는 가짜로 막음)
    import collect
    collect.last_top_n_stocks = lambda n: [{"ticker": "005930", "name": "삼성전자", "market": "KOSPI", "market_cap": 1}]
    collect.upsert_stock = lambda *a: None
    assert [s["ticker"] for s in collect.get_top_n_stocks(2)] == ["005930"]
    rows = [{"ticker": t, "name": t, "market": "KOSDAQ", "market_cap": c} for t, c in (("A", 5), ("B", 9), ("C", 7))]
    assert [s["ticker"] for s in collect.get_top_n_stocks(2, rows)] == ["B", "C"]

    # 거시 지표는 KRX 웹으로 가지 않는다 (FDR이 접두어 없는 KS11·KQ11을 KrxIndexReader로 보냄 - D36)
    # 출처 접두어(KRX 외)를 붙이거나 환율(USD/KRW)만 허용한다 - FDR 버전마다 기본 출처가 바뀐다
    for sym in collect.MARKET_INDEX_SYMBOLS.values():
        src = sym.split(":")[0] if ":" in sym else None
        assert (src and not src.startswith("KRX")) or (src is None and "/" in sym), sym
    print("collect self-check passed")

"""train_model 저장 판정 자가점검 - 실행: python test_train_model.py"""
import pandas as pd

from train_model import krx_day, passes_auc_gate

if __name__ == "__main__":
    assert [passes_auc_gate(a) for a in (0.55, 0.60, 0.50, float("nan"), None)] == [True, True, False, False, False]

    # krx_day: pykrx 하루치 → marcap 열, 휴장일(전부 0)은 빈 표
    idx = pd.Index(["005930"], name="티커")
    cap = pd.DataFrame({"종가": [100], "시가총액": [5000], "거래량": [7], "거래대금": [700], "상장주식수": [50]}, index=idx)
    ohlcv = pd.DataFrame({"시가": [99], "고가": [101], "저가": [98], "종가": [100], "거래량": [7],
                          "거래대금": [700], "등락률": [1.5], "시가총액": [5000]}, index=idx)
    row = krx_day(cap, ohlcv, "KOSPI", "2026-12-07").iloc[0]
    assert (row.Code, row.Market, row.Date, row.Marcap, row.Stocks, row.ChangesRatio) == \
        ("005930", "KOSPI", pd.Timestamp("2026-12-07"), 5000.0, 50.0, 1.5)
    assert krx_day(cap * 0, ohlcv * 0, "KOSPI", "2026-12-05").empty
    print("train_model self-check passed")

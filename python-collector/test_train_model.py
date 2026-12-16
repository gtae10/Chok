"""train_model 저장 판정 자가점검 - 실행: python test_train_model.py"""
import pandas as pd

from train_model import openapi_day, passes_auc_gate

if __name__ == "__main__":
    assert [passes_auc_gate(a) for a in (0.55, 0.60, 0.50, float("nan"), None)] == [True, True, False, False, False]

    # openapi_day: KRX Open API 하루치 → marcap 열 (쉼표·음수 등락률 처리), 휴장일(빈 목록)은 빈 표 (D38)
    raw = [{"ISU_CD": "005930", "TDD_CLSPRC": "171700", "TDD_OPNPRC": "174500", "TDD_HGPRC": "176400", "TDD_LWPRC": "169400",
            "ACC_TRDVOL": "20942419", "ACC_TRDVAL": "3601019465627", "FLUC_RT": "-2.17", "MKTCAP": "1,003,806,036,993,600",
            "LIST_SHRS": "5846278608"}]
    row = openapi_day(raw, "KOSPI", "2026-12-15").iloc[0]
    assert (row.Code, row.Market, row.Date, row.Marcap, row.Stocks, row.ChangesRatio, row.Close) == \
        ("005930", "KOSPI", pd.Timestamp("2026-12-15"), 1003806036993600, 5846278608, -2.17, 171700), row
    assert openapi_day([], "KOSPI", "2026-12-13").empty
    print("train_model self-check passed")

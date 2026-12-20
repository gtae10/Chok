"""evaluate_hit_rate 자가점검 - 실행: python test_evaluate_hit_rate.py"""
import pandas as pd

from evaluate_hit_rate import forward, graded, score

if __name__ == "__main__":
    d = pd.bdate_range("2026-01-05", periods=4)
    close = pd.DataFrame({"A": [1, 100, 110, 121], "B": [1, 100, 90, 80], "C": [1, 100, 101, 100]}, index=d, dtype=float)
    f = forward(close, 1)
    first = f[f.d == d[0]].set_index("ticker").ret.round(4).to_dict()
    assert first == {"A": 0.10, "B": -0.10, "C": 0.01}, first   # 당일(1원)이 아니라 다음 날 종가(100원) 진입
    assert f.d.max() == d[1]                                     # 미래 시세가 없는 날은 빠진다

    m = score(f[f.d == d[0]].assign(g=["BUY", "SELL", "BUY"]))
    assert graded(m, "up", "down").ok.tolist() == [True, True, True]
    assert graded(m, "beat", "lag").ok.tolist() == [True, True, False]  # C는 중앙값과 같아 이긴 게 아니다
    print("evaluate_hit_rate self-check passed")

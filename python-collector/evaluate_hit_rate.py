"""실전 추천 적중률 (docs/PREDICTION.md의 숫자) - 실행: python evaluate_hit_rate.py  (DB 읽기만, KRX 호출 없음)
BUY/SELL 등급과 화면의 상승확률이 실제 방향을 맞힌 비율. 진입은 다음 거래일 종가(18:30 분석은 장 마감 뒤라 당일 종가로는 못 산다).
같은 날 종목들은 함께 움직이므로 95% 구간은 종목이 아니라 h거래일 묶음 단위로 재표집해 구한다."""
import warnings

import numpy as np
import pandas as pd

import db

warnings.filterwarnings("ignore", category=UserWarning)  # pandas의 비 SQLAlchemy 연결 경고
SPLIT_JUMP = 0.31  # KRX 하루 가격제한폭(30%)을 넘으면 분할·재상장으로 보고 그 종목을 뺀다


def forward(close, h):
    """다음 거래일 종가에 사서 h거래일 보유한 수익률 (d, ticker, ret)."""
    f = (close.shift(-h - 1) / close.shift(-1) - 1).rename_axis(index="d", columns="ticker")
    return f.stack().dropna().rename("ret").reset_index()


def score(m):
    """up/down = 실제 방향, beat/lag = 그날 종목 중앙값보다 위/아래."""
    med = m.groupby("d").ret.transform("median")
    return m.assign(up=m.ret > 0, down=m.ret < 0, beat=m.ret > med, lag=m.ret < med)


def graded(m, buy, sell):
    """BUY는 buy열, SELL은 sell열이 맞으면 적중."""
    m = m[m.g.isin(["BUY", "SELL"])]
    return m.assign(ok=np.where(m.g == "BUY", m[buy], m[sell]))


def show(name, m, col, days, h):
    a = m.groupby(days.get_indexer(m.d) // h)[col].agg(["sum", "size"]).to_numpy(float)
    s = a[np.random.default_rng(0).integers(len(a), size=(5000, len(a)))].sum(axis=1)
    lo, hi = np.percentile(s[:, 0] / s[:, 1], [2.5, 97.5])
    print(f"  {name:<22} {m[col].mean():6.1%}  [{lo:.1%} ~ {hi:.1%}]  {len(m)}건, 구간 {len(a)}개")


def main():
    with db.get_conn() as c:
        r = pd.read_sql("SELECT rec_date d, ticker, recommendation g, rise_probability p, probability_horizon_days ph, "
                        "price_date FROM recommendations", c)
        px = pd.read_sql("SELECT ticker, trade_date d, close_price c FROM price_history WHERE trade_date >= '2026-06-01'", c)
    r["d"], r["price_date"], px["d"] = pd.to_datetime(r.d), pd.to_datetime(r.price_date), pd.to_datetime(px.d)
    close = px.pivot(index="d", columns="ticker", values="c").astype(float).sort_index()
    days = close.index
    split = close.columns[(close.pct_change(fill_method=None).abs() > SPLIT_JUMP).any()]
    prev = pd.Series(days[np.maximum(days.searchsorted(r.d) - 1, 0)], index=r.index)
    r = r[~(r.price_date < prev) & r.d.isin(days) & ~r.ticker.isin(split)]  # 시세 밀림(D37)·휴일·분할 제외
    r = r.assign(g=r.g.replace("STRONG_BUY", "BUY"))
    print(f"분할 의심으로 제외: {len(split)}/{close.shape[1]}종목", list(split))

    for h in (5, 20):
        m = r.merge(forward(close, h), on=["d", "ticker"])
        m = score(m[m.groupby("d").ret.transform("size") >= 30])
        print(f"{h}거래일 ({m.d.min():%Y-%m-%d} ~ {m.d.max():%Y-%m-%d} 추천)")
        show("전체 상승 비율", m, "up", days, h)
        show("전체 하락 비율", m, "down", days, h)
        show("BUY 상승", m[m.g == "BUY"], "up", days, h)
        show("SELL 하락", m[m.g == "SELL"], "down", days, h)
        show("BUY+SELL 방향", graded(m, "up", "down"), "ok", days, h)
        show("BUY+SELL 중앙값 대비", graded(m, "beat", "lag"), "ok", days, h)

    for h, g in r.dropna(subset=["p", "ph"]).groupby("ph"):
        m = g.merge(forward(close, int(h)), on=["d", "ticker"])
        if m.empty:
            continue
        m = m.assign(up=m.ret > 0, ok=(m.p > 50) == (m.ret > 0))
        print(f"상승확률 {int(h)}거래일 모델: 평균 예측 {m.p.mean():.1f}%")
        show("실제 상승 비율", m, "up", days, int(h))
        show("방향 적중", m, "ok", days, int(h))


if __name__ == "__main__":
    main()

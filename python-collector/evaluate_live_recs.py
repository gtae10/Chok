"""실전 추천 수익률 집계 (docs/PORTFOLIO.md 2.1의 숫자) - 실행: python evaluate_live_recs.py
recommendations에 매일 남은 종합점수로 "그날 상위 10 / 하위 10 / 분석 전체(동일가중)"의 h거래일 뒤 수익률을
선정일 종가 기준으로 잰다. 창은 h거래일 간격으로 겹치지 않게 뽑는다. DB 접속은 다른 스크립트처럼 DB_USER/DB_PASSWORD."""
import warnings

import pandas as pd

import db

warnings.filterwarnings("ignore", category=UserWarning)  # pandas의 비 SQLAlchemy 연결 경고
COST = 0.003  # 왕복 비용, baseline_metrics와 같은 가정


def non_overlapping(dates, days, h):
    pos = {d: i for i, d in enumerate(days)}
    picked, last = [], None
    for d in sorted(dates):
        if d in pos and (last is None or pos[d] - last >= h):
            picked.append(d)
            last = pos[d]
    return picked


def main():
    with db.get_conn() as c:
        recs = pd.read_sql("SELECT rec_date d, ticker, final_score, recommendation grade FROM recommendations", c)
        px = pd.read_sql("SELECT ticker, trade_date, close_price FROM price_history WHERE trade_date >= '2026-06-01'", c)
        ks = pd.read_sql("SELECT trade_date, kospi_close FROM market_indicators WHERE kospi_close IS NOT NULL", c)
    recs["d"] = pd.to_datetime(recs["d"])
    recs = recs.drop_duplicates(["d", "ticker"], keep="last")  # 하루 여러 번 분석하면 마지막 회차
    close = px.assign(trade_date=pd.to_datetime(px.trade_date)).pivot(
        index="trade_date", columns="ticker", values="close_price").astype(float).sort_index()
    kospi = ks.assign(trade_date=pd.to_datetime(ks.trade_date)).set_index("trade_date")["kospi_close"].astype(float)

    for h in (5, 20):
        fwd = close.shift(-h) / close - 1
        kfwd = kospi.shift(-h) / kospi - 1
        rows = []
        for d, g in recs.groupby("d"):
            if d not in fwd.index:
                continue
            v = fwd.loc[d, fwd.columns.intersection(g.ticker)].dropna()
            if len(v) < 30:
                continue
            sc = g.set_index("ticker").final_score.reindex(v.index)
            rows.append((d, v[sc.nlargest(10).index].mean(), v[sc.nsmallest(10).index].mean(), v.mean(), kfwd.get(d)))
        r = pd.DataFrame(rows, columns=["d", "top", "bot", "all", "kospi"])
        r = r[r.d.isin(non_overlapping(r.d, close.index, h))]
        ex = r.top - r["all"]
        cum = lambda s: (1 + s).prod() - 1
        print(f"h={h}: 창 {len(r)}개 ({r.d.min():%Y-%m-%d}~{r.d.max():%Y-%m-%d})")
        print(f"  창 평균  상위10 {r.top.mean():+.2%} | 하위10 {r.bot.mean():+.2%} | 전체 {r['all'].mean():+.2%} | "
              f"상위-전체 {ex.mean():+.2%} (>0 {(ex > 0).sum()}/{len(r)})")
        print(f"  누적     상위10 {cum(r.top):+.1%} (비용 반영 {cum(r.top - COST):+.1%}) | 하위10 {cum(r.bot):+.1%} | "
              f"전체 {cum(r['all']):+.1%} | KOSPI {cum(r.kospi):+.1%}")

        g = recs.merge(fwd.stack().rename("ret").reset_index().rename(columns={"trade_date": "d"}), on=["d", "ticker"])
        g["ex"] = g.ret - g.groupby("d").ret.transform("mean")
        g = g[g.d.isin(r.d)]  # 등급별도 같은 겹치지 않는 창만
        print("  등급별 초과수익:", ", ".join(f"{k} {v:+.2%}(n={n})" for k, (v, n) in
                                     g.groupby("grade").ex.agg(["mean", "size"]).iterrows()))


if __name__ == "__main__":
    main()

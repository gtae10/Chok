"""
reference_pre_period.py — 태그 정의 전 기간(2026-06-27 ~ 09-29) 참고치. 판정에 섞지 않는다 (P2·P3).

그 기간엔 tag_snapshots가 없어서 태그를 v1 규칙으로 다시 계산한다.
  시세·순발행·DART 태그: evaluate_tags 백테스트와 같은 계산(marcap PIT + 공시 캐시)
  뉴스 태그: news_sentiment에서 그날까지 분석이 끝난(analyzed_at < 다음날) 기사만, 거래일 3일 창의 |점수| 최대값.
             진입은 evaluate_tags.live와 같이 다음 거래일 종가 (D34)
유니버스·초과수익 = 그날 분석(recommendations)된 종목, DB 종가 - evaluate_tags.live와 같다.
한계: 태그 경계(뉴스 0.8, D13)는 09-30 데이터를 보고 정했고, 06-27~07-23 감성분석 장애로
      뉴스 점수 일부가 폴백값이라 뉴스 태그가 덜 붙었을 수 있다.

실행: python reference_pre_period.py  ->  model/reference_pre_period_result.json
"""
import json
import os

import numpy as np
import pandas as pd

import db
from evaluate_tags import add_dart_days, summarize_with_news_lag, tags_for_day, log
from train_model import load_pit_price_history

START, END = pd.Timestamp("2026-06-27"), pd.Timestamp("2026-09-29")
MATERIAL_NEWS_THRESHOLD = 0.8          # TagService.MATERIAL_NEWS_THRESHOLD (D13)
NEWS_LOOKBACK_TRADING_DAYS = 3         # chok.analysis.news-lookback-days (D31)
RESULT_PATH = os.path.join("model", "reference_pre_period_result.json")


def main():
    with db.get_conn() as conn:
        recs = pd.read_sql("SELECT rec_date AS trade_date, ticker FROM recommendations", conn)
        prices = pd.read_sql("SELECT ticker, trade_date, close_price FROM price_history", conn)
        news = pd.read_sql("SELECT ticker, news_date, sentiment_score, analyzed_at FROM news_sentiment "
                           "WHERE sentiment_score IS NOT NULL AND (backfilled IS NULL OR backfilled = 0)", conn)
    for df, col in ((recs, "trade_date"), (prices, "trade_date"), (news, "news_date"), (news, "analyzed_at")):
        df[col] = pd.to_datetime(df[col])
    close = prices.pivot(index="trade_date", columns="ticker", values="close_price").astype(float).sort_index()
    cal = close.index
    recs = recs[recs["trade_date"].between(START, END) & recs["trade_date"].isin(cal)]
    dates = sorted(pd.Timestamp(d) for d in recs["trade_date"].unique())
    log.info("참고 기간 분석일(거래일) %d일: %s ~ %s", len(dates), dates[0].date(), dates[-1].date())

    # 시세·순발행·DART 태그 - evaluate_tags.backtest와 같은 특징
    p, _ = load_pit_price_history(extra_cols=("Marcap",))
    p = p.sort_values(["ticker", "trade_date"])
    g = p.groupby("ticker")["close_price"]
    p["momentum12m"] = g.shift(21) / g.shift(252) - 1
    p["gap52"] = p["close_price"] / g.transform(lambda s: s.shift(1).rolling(252).max()) - 1
    p["vol60"] = g.transform(lambda s: s.pct_change().rolling(60).std())
    shares = p["Marcap"] / p["close_price"]
    p["issuance252"] = np.log(shares / shares.groupby(p["ticker"]).shift(252))
    p = p.replace([np.inf, -np.inf], np.nan)
    pit_cal = pd.Index(sorted(p["trade_date"].unique()))
    day_df = add_dart_days(p.merge(recs, on=["ticker", "trade_date"], how="inner"), pit_cal)
    tag_rows = [tags_for_day(d).assign(trade_date=t) for t, d in day_df.groupby("trade_date")]

    # 뉴스 태그 - RecommendationService.strongestRecentNewsScore와 같은 창(거래일 3일 전부터 그날까지)
    for t in dates:
        start = cal[max(0, cal.get_loc(t) - NEWS_LOOKBACK_TRADING_DAYS)]
        n = news[news["news_date"].between(start, t) & (news["analyzed_at"] < t + pd.Timedelta(days=1))
                 & news["ticker"].isin(recs.loc[recs["trade_date"] == t, "ticker"])]
        if n.empty:
            continue
        top = n.loc[n["sentiment_score"].abs().groupby(n["ticker"]).idxmax(), ["ticker", "sentiment_score"]]
        for tag, m in (("NEWS_POS", top["sentiment_score"] >= MATERIAL_NEWS_THRESHOLD),
                       ("NEWS_NEG", top["sentiment_score"] <= -MATERIAL_NEWS_THRESHOLD)):
            tag_rows.append(pd.DataFrame({"ticker": top.loc[m, "ticker"], "tag": tag, "trade_date": t}))
    tag_rows = pd.concat(tag_rows, ignore_index=True)

    universe = recs.groupby("trade_date")["ticker"].apply(set).to_dict()
    judged, same_day = summarize_with_news_lag(tag_rows, close, universe)  # 뉴스 태그는 다음 거래일 종가 진입 (D34)
    result = {
        "note": "참고치 - 태그 정의(2026-09-30) 전 기간을 v1 규칙으로 다시 계산. 실전 판정에 섞지 않는다",
        "period": [str(dates[0].date()), str(dates[-1].date())], "tradingDays": len(dates),
        "reference": judged, "referenceNewsSameDayEntry": same_day,
    }
    with open(RESULT_PATH, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    for h, r in result["reference"].items():
        for tag, s in r.items():
            log.info("%2d일 %-15s 사건 %4s 창 %s 창평균 %s 가설방향 %s", h, tag, s["events"], s.get("windows"),
                     s.get("windowMean"), s.get("windowsExpectedSign"))


if __name__ == "__main__":
    main()

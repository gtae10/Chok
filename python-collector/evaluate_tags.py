"""
evaluate_tags.py — 태그별 시장 대비 성과 집계 (C1). 태그 정의·판정 기준의 정본은 docs/PROJECT_PLAN.md 4·5장.

두 가지를 나란히 본다.
  backtest : marcap PIT(날짜별 시총 상위 N)에서 태그를 과거 날짜마다 다시 계산한 결과 - 1차 필터.
             뉴스 태그는 과거 뉴스를 소급 수집할 수 없어 제외된다.
  live     : tag_snapshots(분석 때마다 실제 화면에 붙은 태그) + price_history - 최종 판정.
             뉴스 태그는 다음 거래일 종가 진입(D34). 같은 날 진입 값은 liveNewsSameDayEntry에 비교용으로만.

성과 = 태그 종목의 h영업일 뒤 수익률 - 그날 분석 종목 전체의 평균 ("시장 대비").
  중앙값이 아니라 평균 대비인 이유: 수익률은 오른쪽 꼬리가 길어 "수익률 - 중앙값"의 평균은 아무 종목
  묶음이나 양수로 나온다(첫 실행에서 가설이 반대인 태그까지 전부 +로 나와 바로잡음 - 보조지표 실험과 같은 함정).
판정은 겹치지 않는 창(h영업일 간격으로 뽑은 날짜)으로만 센다 - 매일의 관측은 h일씩 겹쳐서
따로 세면 표본 수가 부풀려진다. 모든 날짜 평균(allDatesMean)은 참고로만 같이 적는다.

  ksTrendLive : KS_TREND 실전 판정(PROJECT_PLAN D17 사전 등록) - market_indicators의 KS11 확정 종가.

실행: python evaluate_tags.py            (backtest + live + ksTrendLive)
      python evaluate_tags.py --live-only (기존 결과 파일의 backtest는 그대로 두고 live·ksTrendLive만 갈아끼운다)
실패한 집계(DB 없음 등)는 기존 파일의 값을 지우지 않는다.
결과: model/tag_evaluation_result.json
"""
import argparse
import datetime
import glob
import json
import logging
import os

import numpy as np
import pandas as pd

import db
from evaluate_hit_rate import SPLIT_JUMP
from train_model import load_pit_price_history

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

HORIZONS = [5, 20, 50]
RESULT_PATH = os.path.join("model", "tag_evaluation_result.json")

# ── 판정 기준 v1 (2026-09-30 고정, 실전 기록 시작 전) ── 바꾸면 PROJECT_PLAN.md 5장과 함께 바꾼다
EXPECTED_SIGN = {  # 사전 가설 - 반대 방향으로 나오면 크기와 무관하게 불통과
    "MOMENTUM_TOP20": +1, "LOW_VOL20": +1, "ISSUANCE_UP": -1,
    "BUYBACK": +1, "NEWS_POS": +1, "NEWS_NEG": -1, "BREAKOUT_52W": +1,
    "DART_BUYBACK": +1, "DART_DILUTION": -1,  # 2026-11-12 추가 (PROJECT_PLAN D21)
}
MIN_WINDOWS = 6               # 겹치지 않는 창 최소 개수
MIN_SAME_SIGN_SHARE = 0.7     # 가설 방향과 같은 부호인 창 비율
MIN_ABS_EXCESS = {5: 0.005, 20: 0.01, 50: 0.02}  # 창 평균 초과수익 크기 (왕복 거래비용 약 0.3% 위)

# ── 태그 규칙: TagService.compute(Java)와 같은 규칙. 한쪽을 바꾸면 TagService.VERSION과 함께 둘 다 ──
TOP_SHARE = 0.2
ISSUANCE_THRESHOLD = 0.02
DART_WINDOW_DAYS = 20  # 접수일 다음 거래일 = 1일째 ~ 20일째
# 18:30 분석은 장 마감(15:30) 뒤 기사까지 본다 - 그날 종가 진입이면 미래 정보가 섞여 다음 거래일 종가로 진입 (D34)
NEWS_TAGS = ("NEWS_POS", "NEWS_NEG")
NEWS_ENTRY_LAG = 1


def top_share_mask(values: pd.Series, share: float) -> pd.Series:
    """TagService.topShareCutoff와 같음: 값 있는 종목 중 상위 ceil(n*share)번째 값 이상."""
    v = values.dropna()
    if v.empty:
        return pd.Series(False, index=values.index)
    k = max(1, int(np.ceil(len(v) * share)))
    cutoff = v.sort_values(ascending=False).iloc[k - 1]
    return values >= cutoff


def tags_for_day(day: pd.DataFrame) -> pd.DataFrame:
    """day: 한 날짜의 유니버스 (ticker, momentum12m, vol60, issuance252, gap52, dart_buyback_days,
    dart_dilution_days = 최근 공시 접수일 이후 거래일 수, 없으면 NaN) -> (ticker, tag) 행."""
    masks = {
        "MOMENTUM_TOP20": top_share_mask(day["momentum12m"], TOP_SHARE),
        "LOW_VOL20": top_share_mask(-day["vol60"], TOP_SHARE),
        "ISSUANCE_UP": day["issuance252"] >= ISSUANCE_THRESHOLD,
        "BUYBACK": day["issuance252"] <= -ISSUANCE_THRESHOLD,
        "BREAKOUT_52W": day["gap52"] >= 0,
        "DART_BUYBACK": day["dart_buyback_days"].between(1, DART_WINDOW_DAYS),
        "DART_DILUTION": day["dart_dilution_days"].between(1, DART_WINDOW_DAYS),
    }
    return pd.concat([pd.DataFrame({"ticker": day.loc[m.fillna(False), "ticker"], "tag": tag})
                      for tag, m in masks.items()], ignore_index=True)


def excess_returns(close: pd.DataFrame, universe: dict, h: int, lag: int = 0) -> pd.DataFrame:
    """close: 날짜 x 종목 종가(거래일 행). 그날 유니버스 평균 대비 h영업일 초과수익 (date, ticker, excess).
    lag: 진입을 기록일 종가가 아니라 lag거래일 뒤 종가로 미룬다 (뉴스 태그 = 1, D34)."""
    fwd = close.shift(-h - lag) / close.shift(-lag) - 1
    rows = []
    for date, tickers in universe.items():
        if date not in fwd.index:
            continue
        v = fwd.loc[date, fwd.columns.intersection(list(tickers))].dropna()
        if len(v) >= 10:
            rows.append(pd.DataFrame({"trade_date": date, "ticker": v.index, "excess": (v - v.mean()).values}))
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["trade_date", "ticker", "excess"])


def non_overlapping_dates(dates, trading_days: pd.Index, h: int) -> list:
    """정렬된 날짜 중 직전에 뽑은 날짜보다 h거래일 이상 뒤인 날짜만 순서대로 뽑는다."""
    pos = {d: i for i, d in enumerate(trading_days)}
    picked, last = [], None
    for d in sorted(dates):
        if d in pos and (last is None or pos[d] - last >= h):
            picked.append(d)
            last = pos[d]
    return picked


def summarize(tag_rows: pd.DataFrame, excess: pd.DataFrame, trading_days: pd.Index, h: int) -> dict:
    ev = tag_rows.merge(excess, on=["trade_date", "ticker"], how="inner")
    out = {}
    for tag in EXPECTED_SIGN:
        e = ev[ev["tag"] == tag]
        if e.empty:
            out[tag] = {"events": 0, "verdict": "기록 없음"}
            continue
        per_date = e.groupby("trade_date")["excess"].mean()
        windows = per_date.loc[non_overlapping_dates(per_date.index, trading_days, h)]
        mean = float(windows.mean()) if len(windows) else None
        same = int((np.sign(windows) == EXPECTED_SIGN[tag]).sum())
        passed = (len(windows) >= MIN_WINDOWS and mean is not None
                  and np.sign(mean) == EXPECTED_SIGN[tag] and abs(mean) >= MIN_ABS_EXCESS[h]
                  and same / len(windows) >= MIN_SAME_SIGN_SHARE)
        out[tag] = {
            "events": int(len(e)), "dates": int(per_date.size),
            "allDatesMean": round(float(per_date.mean()), 4),
            "windows": int(len(windows)), "windowMean": round(mean, 4) if mean is not None else None,
            "windowsExpectedSign": same,
            "verdict": "통과" if passed else ("창 부족" if len(windows) < MIN_WINDOWS else "불통과"),
        }
    return out


def add_dart_days(day_df: pd.DataFrame, dates: pd.Index):
    """종목·날짜별 '묶음의 가장 최근 공시 접수일 이후 거래일 수' 열 (TagService.tradingDaysBetween과 같은 셈).
    experiment_dart_events가 남긴 data/dart/list_*.json 캐시만 쓴다 (API 호출 0회).
    ponytail: 캐시는 2026-11-07 수집분까지라 그 뒤 날짜와 캐시 없는 종목은 '사건 없음'으로 잡힌다 -
    백테스트 최근 구간을 늘리려면 캐시를 다시 받아야 한다."""
    from collect import tag_event
    from experiment_dart_events import CACHE_DIR
    first = {}  # (ticker, 묶음) -> 접수일 다음 거래일의 위치들
    for path in glob.glob(os.path.join(CACHE_DIR, "list_*.json")):
        ticker = os.path.basename(path)[len("list_"):-len(".json")]
        with open(path, encoding="utf-8") as f:
            for row in json.load(f):
                b = tag_event(row["report_nm"])
                if b:
                    first.setdefault((ticker, b), []).append(dates.searchsorted(pd.Timestamp(row["rcept_dt"]), "right"))
    p = dates.get_indexer(day_df["trade_date"])
    for b in ("buyback", "dilution"):
        out = np.full(len(day_df), np.nan)
        for t, idx in day_df.groupby("ticker").indices.items():
            ev = np.sort(first.get((t, b), []))
            if len(ev):
                k = np.searchsorted(ev, p[idx], "right") - 1  # 그날까지 '다음 거래일'이 온 가장 최근 사건
                out[idx] = np.where(k >= 0, p[idx] - ev[np.maximum(k, 0)] + 1, np.nan)
        day_df[f"dart_{b}_days"] = out
    return day_df


def backtest() -> dict:
    price_df, universe_df = load_pit_price_history(extra_cols=("Marcap",))
    price_df = price_df.sort_values(["ticker", "trade_date"])
    g = price_df.groupby("ticker")["close_price"]
    # TechnicalAnalysisService.momentum12m / volatility60, collect.compute_issuance와 같은 정의
    price_df["momentum12m"] = g.shift(21) / g.shift(252) - 1
    price_df["gap52"] = price_df["close_price"] / g.transform(lambda s: s.shift(1).rolling(252).max()) - 1
    price_df["vol60"] = g.transform(lambda s: s.pct_change().rolling(60).std())
    shares = price_df["Marcap"] / price_df["close_price"]
    price_df["issuance252"] = np.log(shares / shares.groupby(price_df["ticker"]).shift(252))
    price_df = price_df.replace([np.inf, -np.inf], np.nan)

    close = price_df.pivot(index="trade_date", columns="ticker", values="close_price").sort_index()
    day_df = add_dart_days(price_df.merge(universe_df, on=["ticker", "trade_date"], how="inner"), close.index)
    tag_rows = pd.concat([tags_for_day(d).assign(trade_date=date) for date, d in day_df.groupby("trade_date")],
                         ignore_index=True)
    universe = universe_df.groupby("trade_date")["ticker"].apply(set).to_dict()
    log.info("backtest: %s ~ %s, 태그 %d건", close.index.min().date(), close.index.max().date(), len(tag_rows))
    return {h: summarize(tag_rows, excess_returns(close, universe, h), close.index, h) for h in HORIZONS}


def live() -> tuple:
    """(판정용 결과, 뉴스 태그 같은 날 진입 참고치) - summarize_with_news_lag 참고."""
    with db.get_conn() as conn:
        tag_rows = pd.read_sql("SELECT snap_date AS trade_date, ticker, tag FROM tag_snapshots", conn)
        recs = pd.read_sql("SELECT rec_date AS trade_date, ticker, price_date FROM recommendations", conn)
        prices = pd.read_sql("SELECT ticker, trade_date, close_price FROM price_history", conn)
    if tag_rows.empty:
        log.info("live: tag_snapshots 기록 없음 - 분석이 한 번 이상 끝나야 쌓이기 시작한다")
        return {}, {}
    for df in (tag_rows, recs, prices):
        df["trade_date"] = pd.to_datetime(df["trade_date"])
    close = prices.pivot(index="trade_date", columns="ticker", values="close_price").astype(float).sort_index()
    tag_rows, recs = drop_stale_price_rows(tag_rows, recs, close.index)
    tag_rows, recs, close = drop_split_tickers(tag_rows, recs, close)
    # 유니버스 = 태그가 기록된 날짜에 분석된 종목 전체
    recs = recs[recs["trade_date"].isin(tag_rows["trade_date"].unique())]
    universe = recs.groupby("trade_date")["ticker"].apply(set).to_dict()
    log.info("live: %s ~ %s, 태그 %d건", tag_rows["trade_date"].min().date(),
             tag_rows["trade_date"].max().date(), len(tag_rows))
    return summarize_with_news_lag(tag_rows, close, universe)


def drop_split_tickers(tag_rows: pd.DataFrame, recs: pd.DataFrame, close: pd.DataFrame):
    """태그 기록 기간에 하루 31% 넘게 움직인 종목(액면분할·재상장 의심)을 뺀다. Open API 시세는 수정주가가
    아니라 분할하면 수익률이 수십 % 튄다. 적중률 계산(evaluate_hit_rate)과 같은 기준이고, 뺀 종목 수를 남긴다."""
    since = close.loc[tag_rows["trade_date"].min():]
    split = since.columns[(since.pct_change(fill_method=None).abs() > SPLIT_JUMP).any()]
    log.info("분할 의심으로 제외: %d/%d종목 %s", len(split), since.shape[1], list(split))
    return (tag_rows[~tag_rows["ticker"].isin(split)], recs[~recs["ticker"].isin(split)],
            close.drop(columns=split))


def drop_stale_price_rows(tag_rows: pd.DataFrame, recs: pd.DataFrame, trading_days: pd.Index):
    """시세가 밀린 채 분석된 (날짜, 종목)을 태그·유니버스에서 뺀다 (D36: KRX 수집 중지 기간 등).
    밀림 = price_date가 rec_date의 직전 거래일보다 오래됨. 오전 실행은 전날 종가가 정상이라 남긴다.
    price_date가 없는 옛 기록(2026-12-13 전)은 알 수 없으니 남긴다."""
    days = trading_days.sort_values()
    pos = days.searchsorted(recs["trade_date"], side="left")   # rec_date보다 앞선 거래일 수
    prev = pd.Series([days[i - 1] if i > 0 else pd.NaT for i in pos], index=recs.index)
    stale = recs["price_date"].notna() & (pd.to_datetime(recs["price_date"]) < prev)
    if stale.any():
        log.info("시세 밀림으로 제외: %d건 (%s)", int(stale.sum()),
                 ", ".join(str(d.date()) for d in sorted(recs.loc[stale, "trade_date"].unique())))
    bad = set(zip(recs.loc[stale, "trade_date"], recs.loc[stale, "ticker"]))
    keep = [k not in bad for k in zip(tag_rows["trade_date"], tag_rows["ticker"])]
    return tag_rows[keep], recs[~stale]


def summarize_with_news_lag(tag_rows: pd.DataFrame, close: pd.DataFrame, universe: dict):
    """(판정용, 뉴스 태그 같은 날 진입 참고치). 뉴스 태그만 NEWS_ENTRY_LAG 거래일 뒤 종가 진입 (D34).
    같은 날 진입 값은 D34 전 방식 - 판정엔 쓰지 않고 비교용으로만 남긴다."""
    judged, same_day = {}, {}
    for h in HORIZONS:
        now = summarize(tag_rows, excess_returns(close, universe, h), close.index, h)
        nxt = summarize(tag_rows[tag_rows["tag"].isin(NEWS_TAGS)],
                        excess_returns(close, universe, h, lag=NEWS_ENTRY_LAG), close.index, h)
        judged[h] = {t: (nxt[t] if t in NEWS_TAGS else s) for t, s in now.items()}
        same_day[h] = {t: now[t] for t in NEWS_TAGS}
    return judged, same_day


# ── KS_TREND 실전 판정 (D17 사전 등록, 2026-11-10) ── 바꾸지 않는다
KS_TREND_START = pd.Timestamp("2026-11-11")
KS_TREND_HORIZONS = [20, 50]
KS_TREND_MIN_REGIMES = 2


def ks_trend_judge(ks: pd.Series) -> dict:
    """ks: 거래일 인덱스 KS11 확정 종가. 신호 = 종가 > MA200(T 포함), 시작일 이후 신호만, T+1 종가 진입,
    기준선 = 시작일 이후 모든 날 T+1 진입 h일 수익 평균. 판정·국면은 experiment_entry_round2 그대로."""
    import experiment_entry_round1 as r1  # 지연 import - 두 실험 스크립트가 이 모듈을 import한다
    import experiment_entry_round2 as r2
    ks = ks.sort_index().astype(float)
    days = ks.index
    ma = ks.rolling(200).mean()
    on = (ks > ma) &(days >= KS_TREND_START)
    ids = r2.regime_ids(on)

    def rows_where(mask):
        return r1.to_entry(pd.DataFrame({"ticker": "KS11", "tag": "KS_TREND", "trade_date": days[mask]}), days)

    on_rows, all_rows = rows_where(on.values), rows_where(days >= KS_TREND_START)
    out = {"start": str(KS_TREND_START.date()), "dataUntil": str(days.max().date()) if len(days) else None,
           "signalDays": int(on.sum()), "horizons": {}}
    saved = r2.et.EXPECTED_SIGN  # r2.judge가 et.EXPECTED_SIGN을 덮어쓴다 - 같은 모듈이면 되돌린다
    try:
        for h in KS_TREND_HORIZONS:
            fwd = ks.shift(-h) / ks - 1
            base = r2.baseline(fwd, all_rows)
            if np.isnan(base):  # 완성된 h일 수익이 아직 하나도 없다 (NaN을 JSON에 쓰지 않는다)
                s = {"windows": 0, "baseline": None, "verdict": "판정 불가"}
            else:
                s = r2.judge(on_rows, fwd, base, days, h, "KS_TREND", ids, KS_TREND_MIN_REGIMES)
                s.setdefault("windows", 0)
                if s["verdict"] in ("창 부족", "기록 없음"):
                    s["verdict"] = "판정 불가"
            out["horizons"][h] = s
    finally:
        r2.et.EXPECTED_SIGN = saved
    return out


def ks_trend_live() -> dict:
    with db.get_conn() as conn:
        df = pd.read_sql("SELECT trade_date, kospi_close FROM market_indicators WHERE kospi_close IS NOT NULL", conn)
    out = ks_trend_judge(df.set_index(pd.to_datetime(df["trade_date"]))["kospi_close"])
    for h, s in out["horizons"].items():
        log.info("ksTrendLive %d일: 창 %d개, 국면 %s, %s", h, s["windows"], s.get("regimes"), s["verdict"])
    return out


def print_table(name: str, result: dict):
    for h, tags in result.items():
        log.info("=== %s %d영업일 (창 %d개 이상, |창 평균| >= %.1f%%, 가설 방향 >= %d%%) ===",
                 name, h, MIN_WINDOWS, MIN_ABS_EXCESS[h] * 100, MIN_SAME_SIGN_SHARE * 100)
        for tag, s in tags.items():
            if s["events"] == 0:
                log.info("  %-15s %s", tag, s["verdict"])
                continue
            log.info("  %-15s 가설 %+d | 사건 %6d | 창 %3d개 평균 %+6.2f%% (가설 방향 %d개) | 전체일 평균 %+6.2f%% | %s",
                     tag, EXPECTED_SIGN[tag], s["events"], s["windows"], (s["windowMean"] or 0) * 100,
                     s["windowsExpectedSign"], s["allDatesMean"] * 100, s["verdict"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live-only", action="store_true")
    args = parser.parse_args()

    old = {}
    try:  # 없을 때만 새로 시작. 깨진 파일은 여기서 멈춘다 - 덮어쓰면 backtest가 조용히 사라진다
        with open(RESULT_PATH, encoding="utf-8") as f:
            old = json.load(f)
    except FileNotFoundError:
        log.info("기존 결과 파일 없음 - 새로 만든다")

    result = {"horizons": HORIZONS, "criteria": {
        "minWindows": MIN_WINDOWS, "minSameSignShare": MIN_SAME_SIGN_SHARE,
        "minAbsExcess": MIN_ABS_EXCESS, "expectedSign": EXPECTED_SIGN}}
    if not args.live_only:
        result["backtest"] = backtest()
        print_table("backtest", result["backtest"])
    try:
        result["live"], result["liveNewsSameDayEntry"] = live()
        result["liveAt"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")  # 화면의 '집계 시각' - 실패하면 이전 값 유지
        print_table("live", result["live"])
    except Exception:  # DB 접속 정보(DB_USER/DB_PASSWORD) 없이 돌려도 backtest는 남긴다
        log.exception("live 집계 실패 (이전 live 값 유지)")
    try:
        result["ksTrendLive"] = ks_trend_live()
    except Exception:
        log.exception("ksTrendLive 집계 실패 (이전 값 유지)")

    result = {**old, **result}  # --live-only의 backtest, 실패한 집계는 이전 값 유지
    tmp = RESULT_PATH + ".tmp"  # 쓰다 죽어도 결과 파일이 잘리지 않게
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2, default=str)
    os.replace(tmp, RESULT_PATH)
    log.info("결과 저장: %s", RESULT_PATH)


if __name__ == "__main__":
    main()

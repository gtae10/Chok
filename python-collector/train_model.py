"""
train_model.py
- marcap(KRX 일별 시총) 기준 "그날의 시총 상위 종목" 시세로 특징(feature)을 계산하고
  (생존편향 제거 - load_pit_price_history 참고),
  로지스틱 회귀로 상승 여부를 학습한다.
- 학습 결과(가중치/절편/정규화 통계)를 JSON으로 저장하면, Java(RiseProbabilityService)가
  그 파일을 읽어 실시간으로 sigmoid(w·((x-mean)/std) + b) 를 계산해 상승확률을 매긴다.

라벨은 두 가지 모드를 지원한다 (파일 상단 LABEL_MODE 설정):
- absolute : N일 뒤 종가가 지금보다 높았는가 (예전 방식) - 시장 전체 상승/하락 국면에 라벨이 크게 좌우됨
- relative : N일 뒤 수익률이 "그날 전체 종목 수익률의 중앙값"보다 높았는가 (기본값)
             평균이 아닌 중앙값을 쓰는 이유: 수익률 분포가 오른쪽으로 길게 늘어져 있어
             평균 기준으로 하면 기간이 길어질수록 클래스 불균형이 심해지는 문제가 있음
             시장 전체가 오르든 내리든 "그 안에서 상대적으로 잘한 종목"을 맞히는 문제로 바뀌어서
             국면 변화(베이스라인이 폴드마다 크게 요동치던 문제)에 덜 흔들릴 것으로 기대.

예측 기간(N일)도 여러 개를 한 번에 스윕해서 비교한다 (SWEEP_HORIZONS 설정).
실제 배포 모델은 그 중 FORWARD_DAYS로 지정한 기간 하나로 학습한다.
설정값은 전부 아래 "설정" 섹션에서 직접 수정하면 됨 (환경변수 불필요).

주의: 여기서 계산하는 8개 배포 특징의 공식은
      Chok(Java)/src/main/java/com/project/Chok/service/TechnicalAnalysisService.java 의
      buildFeatureVector() 와 반드시 동일해야 한다. 한쪽만 고치면 예측이 어긋난다.
      아래 후보 특징(52주 신고가 근접도/상대강도/감성점수/공매도 비중)은 ablation 검증 통과 전까지는
      Java에 반영하지 않는다 - 검증 통과한 것만 buildFeatureVector()에 추가한다
      (거시지표 ablation 때와 동일한 원칙).
"""
import json
import logging
import os
import sys
from datetime import datetime, timezone

import mysql.connector
import numpy as np
import pandas as pd
from mysql.connector import errorcode

import config
import db

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────
# 설정 - 여기 값들을 직접 바꿔서 실험하면 됨 (환경변수 설정 안 해도 됨)
# ─────────────────────────────────────────────────────────────
LABEL_MODE = "relative"          # "relative"(시장대비 상대수익률) 또는 "absolute"(그냥 상승여부)
FORWARD_DAYS = 50                # 실제 배포 모델이 쓸 예측 기간(영업일)
SWEEP_HORIZONS = [3, 5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100]  # 스윕(비교)해볼 기간 후보들
N_FOLDS = 10                     # walk-forward 폴드 개수 (5년치로 데이터가 늘어나 5->10으로 확대)
MIN_SAMPLES = 500                # 학습을 시도할 최소 샘플 수
MODEL_OUTPUT_PATH = os.path.join("model", "rise_model.json")
# ─────────────────────────────────────────────────────────────

FEATURE_NAMES = [
    "priceVsMa5", "ma5VsMa20", "ma20VsMa60", "rsiNorm",
    "macdHistNorm", "bbPercentB", "logVolumeRatio", "momentum90",
]

MOMENTUM_PERIOD = 90  # Java TechnicalAnalysisService.MOMENTUM_PERIOD 와 반드시 동일해야 함

# 시장 전체(종목과 무관하게 그날 공통으로 적용되는) 거시 지표 후보 - ablation으로 검증 후
# 실제로 AUC가 개선될 때만 FEATURE_NAMES에 합류시킨다 (아래 ADOPT_MACRO_FEATURES 참고).
MACRO_FEATURE_NAMES = ["kospiMomentum20", "kosdaqMomentum20", "usdKrwChange20"]
MACRO_MOMENTUM_PERIOD = 20  # 거래일 기준 (MA_MID=20과 동일한 스케일 - 약 1개월)
ADOPT_MACRO_FEATURES = False

# 52주 신고가 근접도 - 현재가 / 최근 252거래일(약 1년) 최고가. 1에 가까울수록 신고가 근접.
# Java TechnicalAnalysisService.HIGH_52W_PERIOD 와 반드시 동일해야 한다.
HIGH52W_PERIOD = 252
HIGH52W_FEATURE = "high52wRatio"
ADOPT_HIGH52W = False

# 시장대비 상대강도 - 종목의 REL_STRENGTH_PERIOD일 수익률에서 "그날 전체 종목의 평균
# 수익률"을 뺀 값. 라벨(label_rel_*)에 쓰는 시장중앙값과 같은 날짜별 groupby 방식이지만,
# 여기서는 라벨이 아니라 입력 특징이라 평균(mean)을 쓴다(요청 사항 그대로).
REL_STRENGTH_PERIOD = 20  # 거래일 기준 (MA_MID=20과 동일한 스케일 - 약 1개월)
REL_STRENGTH_FEATURE = "relativeStrength20"
ADOPT_REL_STRENGTH = False

# 감성점수 특징(작업 2) - 아직 "배관 + 유효표본 확인" 단계라 항상 검증 게이트를 거친다.
# 사람이 뒤집는 스위치가 아니라 애초에 검증 자체가 불가능한 상태를 자동으로 감지해서
# 스킵하는 게이트. 검증 로직은 evaluate_sentiment_feature() 참고.
SENTIMENT_LOOKBACK_DAYS = 7  # 예측 시점 이전(당일 미포함) 최근 며칠 평균을 쓸지
SENTIMENT_FEATURE = "sentimentAvg7d"
ADOPT_SENTIMENT = False  # 검증 통과해도 사람이 walk_forward_detail.json 보고 판단 후 수동 전환

# 감성점수는 기존 특징들과 달리 아직 데이터가 희박해서, 5년치 전체 기간을 기준으로 폴드를
# 나누는 make_time_folds()를 그대로 쓰면 안 된다 - 폴드 하나의 폭이 "누적된 전체
# 히스토리 / (N_FOLDS+1)"로 정해져 데이터가 쌓일수록 계속 넓어지는데(지금 약 4.5개월),
# 감성분석은 최근에야 도입돼 그 폭 하나조차 못 채운다(실측: 0/10 폴드). 그래서 감성
# 데이터가 실제로 존재하는 기간만으로 폴드를 다시 나누는 전용 로직
# (make_time_folds_for_sentiment / evaluate_sentiment_feature)을 따로 둔다.
SENTIMENT_TARGET_FOLD_DAYS = 14  # 폴드 하나의 목표 폭 (달력일 기준, "몇 주" 단위)
MIN_SENTIMENT_FOLDS = 3  # 이 정도는 있어야 "여러 시점 반복검증"이라고 부를 수 있음

# 공매도 잔고 비중(%) - KRX는 T+2에 공개하므로 거래일 D에는 그 종목의 2거래일 전 값을 쓴다
# (달력일이 아니라 그 종목의 가격 거래일 기준 shift). experiment_flow_short.py에서
# 20일 IC -0.068, 10/10 구간 같은 부호. 2023-11 ~ 2025-03 공매도 금지 기간엔 거의 상수다.
SHORT_LAG = 2
SHORT_FEATURE = "shortRatio"
ADOPT_SHORT = False

if ADOPT_MACRO_FEATURES:
    FEATURE_NAMES = FEATURE_NAMES + MACRO_FEATURE_NAMES
if ADOPT_HIGH52W:
    FEATURE_NAMES = FEATURE_NAMES + [HIGH52W_FEATURE]
if ADOPT_REL_STRENGTH:
    FEATURE_NAMES = FEATURE_NAMES + [REL_STRENGTH_FEATURE]
if ADOPT_SENTIMENT:
    FEATURE_NAMES = FEATURE_NAMES + [SENTIMENT_FEATURE]
if ADOPT_SHORT:
    FEATURE_NAMES = FEATURE_NAMES + [SHORT_FEATURE]

MIN_FOLD_TRAIN = 100
MIN_FOLD_TEST = 20


# 생존편향 제거용 point-in-time 유니버스 (README 검증 과정 11번).
# price_history는 "오늘 기준" 시총 상위 종목의 과거 가격이라, 과거 검증 대상이 "결국 대형주가
# 된 종목"으로 치우친다. 학습/검증은 FinanceData/marcap 형식 파일(KRX 전 종목 일별 시총·등락률,
# 2026-12-08부터 pykrx, D38부터 KRX Open API로 이어 붙임)으로 "각 날짜마다 그날의 KOSPI+KOSDAQ 시총 상위 TOP_N"만 쓴다. 서빙(대시보드)은 오늘의
# 상위 종목을 보여주는 게 맞으므로 collect.py/price_history는 그대로 둔다.
MARCAP_DIR = os.path.join("data", "marcap")
PIT_TOP_N = config.TOP_N_STOCKS  # collect.py의 유니버스 크기와 동일
PIT_YEARS_BACK = 5  # price_history(PRICE_HISTORY_DAYS=1825)와 같은 5년

# KRX Open API 일별매매정보 열 → marcap 열. Name·Dept·MarketId·Rank 등 나머지 marcap 열은 쓰는 곳이 없어 비워 둔다
OPENAPI_COLS = {"TDD_CLSPRC": "Close", "TDD_OPNPRC": "Open", "TDD_HGPRC": "High", "TDD_LWPRC": "Low",
                "ACC_TRDVOL": "Volume", "ACC_TRDVAL": "Amount", "FLUC_RT": "ChangesRatio", "MKTCAP": "Marcap",
                "LIST_SHRS": "Stocks"}


def openapi_day(rows, market: str, date) -> pd.DataFrame:
    """Open API 하루치 원본 행 → marcap 행. 휴장일·발표 전(빈 목록)이면 빈 표."""
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    out = df[list(OPENAPI_COLS)].rename(columns=OPENAPI_COLS).apply(
        lambda c: pd.to_numeric(c.astype(str).str.replace(",", ""), errors="coerce")).astype(float)  # 기존 파일과 같은 float
    out["Code"], out["Market"], out["Date"] = df["ISU_CD"].astype(str), market, pd.Timestamp(date)
    return out


def append_marcap_days(path: str, year: int, end) -> int:
    """파일의 마지막 날짜 다음부터 end까지 빠진 거래일을 KRX Open API로 받아 덧붙이고, 추가한 거래일 수를 돌려준다.
    D24(2026-12-08)부터 pykrx 웹으로 이어 붙이다가 D36(약관상 웹 수집 중지)으로 D38부터 Open API.
    KONEX는 승인 안 받음 - 학습은 KOSPI·KOSDAQ만 쓴다. 한 날짜라도 실패하면 그 앞까지만 저장한다."""
    import krx_openapi
    old = pd.read_parquet(path) if os.path.exists(path) else pd.DataFrame()
    start = old["Date"].max() + pd.Timedelta(days=1) if len(old) else pd.Timestamp(year, 1, 1)
    # 이미 있는 종목은 기존 표기(KOSDAQ GLOBAL 등)를 이어 쓴다(학습 유니버스가 안 바뀌게)
    known = old.sort_values("Date").groupby("Code")["Market"].last() if len(old) else pd.Series(dtype=str)
    days = []
    try:
        for d in pd.bdate_range(start, min(pd.Timestamp(end), pd.Timestamp(year, 12, 31))):
            for market, rows in krx_openapi.fetch_day_raw(d.date()).items():
                day = openapi_day(rows, market, d)
                if len(day):
                    day["Market"] = day["Code"].map(known).fillna(day["Market"])
                    days.append(day)
    except krx_openapi.OpenApiError as e:
        log.warning("marcap %d: Open API 실패 - 받은 날까지만 저장: %s", year, e)
    if not days:
        return 0
    new = pd.concat(days, ignore_index=True)
    pd.concat([old, new], ignore_index=True).to_parquet(path + ".part", index=False)
    os.replace(path + ".part", path)
    return new["Date"].nunique()


def ensure_marcap_files(years) -> None:
    """marcap-{year}.parquet = KRX 전 종목 일별 시세·시총(FinanceData/marcap 형식).
    원본 GitHub 저장소가 2026-12-08 사라져(R5, D24) 올해 파일(1월엔 작년 파일도)은 빠진 거래일을
    KRX Open API로 덧붙이고(D38), 그보다 오래된 해는 있는 파일만 쓴다. 갱신에 실패해도 파일이 있으면 그걸로
    진행한다(며칠 늦은 데이터일 뿐)."""
    os.makedirs(MARCAP_DIR, exist_ok=True)
    now = datetime.now()
    # 18시 전엔 오늘치를 받지 않는다 - 장중·집계 전 값이 기록으로 굳지 않게(D23과 같은 문제)
    end = pd.Timestamp(now.date()) - pd.Timedelta(days=0 if now.hour >= 18 else 1)
    for year in years:
        path = os.path.join(MARCAP_DIR, f"marcap-{year}.parquet")
        if not (year == now.year or (year == now.year - 1 and now.month == 1)):
            if not os.path.exists(path):
                raise RuntimeError(f"marcap {year} 파일 없음 - 원본 저장소가 사라져 받을 곳이 없다(D24)")
            continue
        try:
            log.info("marcap %d: %d거래일 추가", year, append_marcap_days(path, year, end))
        except Exception as e:
            if not os.path.exists(path):
                raise RuntimeError(f"marcap {year} 갱신 실패, 기존 파일도 없음: {e}") from e
            log.warning("marcap %d 갱신 실패 - 기존 파일로 진행: %s", year, e)


def load_pit_price_history(extra_cols=()):
    """반환: (price_df, universe)
    price_df: 기간 중 한 번이라도 상위 PIT_TOP_N에 든 종목 전체의 가격 (특징 계산용 - MA60 등
              과거 창은 유니버스 편입 이전 구간도 필요하므로 자르지 않는다)
    universe: 날짜별로 그날 상위 PIT_TOP_N이었던 (ticker, trade_date) - 표본은 여기로 제한
    marcap의 Close는 액면분할 미반영이라, KRX 등락률(ChangesRatio - 분할 시 조정된 기준가
    대비)을 누적곱해 수정주가 지수를 만든다. DB 수정주가와 20일 수익률 99.7% 일치 확인됨.
    extra_cols: 실험용으로 함께 돌려받을 marcap 원본 컬럼 (예: "Amount", "Stocks")"""
    this_year = datetime.now().year
    years = range(this_year - PIT_YEARS_BACK, this_year + 1)
    ensure_marcap_files(years)

    cols = ["Date", "Code", "Market", "Marcap", "ChangesRatio", "Volume"]
    cols += [c for c in extra_cols if c not in cols]
    m = pd.concat([pd.read_parquet(os.path.join(MARCAP_DIR, f"marcap-{y}.parquet"), columns=cols)
                   for y in years], ignore_index=True)
    m = m[m["Market"].isin(["KOSPI", "KOSDAQ"])]
    m["Date"] = pd.to_datetime(m["Date"])
    m["rank"] = m.groupby("Date")["Marcap"].rank(ascending=False, method="first")

    m = m[m["Code"].isin(m.loc[m["rank"] <= PIT_TOP_N, "Code"].unique())].sort_values(["Code", "Date"])
    m["close_price"] = m.groupby("Code")["ChangesRatio"].transform(lambda r: (1 + r.fillna(0) / 100).cumprod())

    price_df = m.rename(columns={"Code": "ticker", "Date": "trade_date", "Volume": "volume"})
    price_df["volume"] = price_df["volume"].astype(float)
    universe = price_df.loc[price_df["rank"] <= PIT_TOP_N, ["ticker", "trade_date"]]
    keep = ["ticker", "trade_date", "close_price", "volume", *extra_cols]
    return price_df[keep].reset_index(drop=True), universe


def restrict_to_universe(dataset: pd.DataFrame, universe: pd.DataFrame, horizons) -> pd.DataFrame:
    """표본을 그날의 유니버스로 제한하고, 상대라벨을 "그날 유니버스 안" 중앙값 기준으로 다시 계산한다
    (build_dataset은 유니버스 밖 종목까지 포함한 중앙값으로 라벨을 만들기 때문)."""
    ds = dataset.merge(universe, on=["ticker", "trade_date"], how="inner")
    for h in horizons:
        col = f"fwd_return_{h}"
        median = ds.groupby("trade_date")[col].transform("median")
        ds[f"label_rel_{h}"] = (ds[col] > median).astype(float).where(ds[col].notna())
    return ds


def load_price_history() -> pd.DataFrame:
    with db.get_conn() as conn:
        query = """
            SELECT ticker, trade_date, close_price, volume
            FROM price_history
            ORDER BY ticker, trade_date ASC
        """
        df = pd.read_sql(query, conn)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df["close_price"] = df["close_price"].astype(float)
    df["volume"] = df["volume"].astype(float)
    return df


def load_market_indicators() -> pd.DataFrame:
    """종목과 무관하게 그날 하루에 공통으로 적용되는 시장 전체 지표 (하루 1행)."""
    with db.get_conn() as conn:
        query = "SELECT trade_date, kospi_close, kosdaq_close, usd_krw_close FROM market_indicators ORDER BY trade_date ASC"
        df = pd.read_sql(query, conn)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    return df


def compute_macro_features(market_df: pd.DataFrame) -> pd.DataFrame:
    """시장 전체 모멘텀 특징을 하루 1행짜리 시계열로 계산한다 (종목별 momentum90과 동일한
    "N일 전 대비 누적변화율" 공식, 종목이 아니라 지수/환율에 적용). trade_date로 종목별
    데이터셋에 조인한다."""
    p = MACRO_MOMENTUM_PERIOD
    out = pd.DataFrame({"trade_date": market_df["trade_date"]})
    out["kospiMomentum20"] = market_df["kospi_close"] / market_df["kospi_close"].shift(p) - 1
    out["kosdaqMomentum20"] = market_df["kosdaq_close"] / market_df["kosdaq_close"].shift(p) - 1
    out["usdKrwChange20"] = market_df["usd_krw_close"] / market_df["usd_krw_close"].shift(p) - 1
    return out


def load_sentiment_scores() -> pd.DataFrame:
    """감성점수 특징(작업 2) 원본 데이터. sentiment_data_quality='OK'인 것만 사용한다 -
    FALLBACK(2026-06-27~07-23 API 장애로 638건이 오염됐던 사고 이후 추가된 플래그)은 물론,
    이 컬럼이 도입되기 전의 과거 레코드(NULL)도 오염 여부를 확인할 방법이 없어 안전하게
    함께 제외한다."""
    with db.get_conn() as conn:
        query = """
            SELECT ticker, rec_date, sentiment_score
            FROM recommendations
            WHERE sentiment_data_quality = 'OK'
            ORDER BY ticker, rec_date ASC
        """
        df = pd.read_sql(query, conn)
    df["rec_date"] = pd.to_datetime(df["rec_date"])
    return df


def compute_sentiment_feature(dataset: pd.DataFrame, sentiment_df: pd.DataFrame) -> pd.DataFrame:
    """각 (ticker, trade_date) 행에 대해 "그 날짜 이전"(당일 미포함) SENTIMENT_LOOKBACK_DAYS일간의
    평균 감성점수를 계산해 SENTIMENT_FEATURE 컬럼으로 붙인다.

    미래 정보 유출 방지: 감성분석은 그날 뉴스를 그날 계산하므로, 당일 분까지 창(window)에
    포함하면 "장 마감 후에야 완성되는 그날 요약"을 예측 시점에 이미 아는 셈이 되어 누수다.
    rolling 계산 후 shift(1)로 당일을 반드시 창에서 밀어내 이 문제를 막는다.
    """
    dataset = dataset.copy()
    if sentiment_df.empty:
        dataset[SENTIMENT_FEATURE] = np.nan
        return dataset

    frames = []
    for ticker, g in sentiment_df.groupby("ticker"):
        daily = g.groupby("rec_date")["sentiment_score"].mean()  # 같은 날 여러 분석 실행 시 평균
        daily = daily.asfreq("D")  # 결측일을 NaN으로 채운 연속 달력 (rolling('N D')에 필요)
        rolling = daily.rolling(window=f"{SENTIMENT_LOOKBACK_DAYS}D", min_periods=1).mean()
        rolling = rolling.shift(1)  # 당일 제외 - "예측 시점 이전"만 남기기 위한 핵심 한 줄
        frames.append(pd.DataFrame({
            "ticker": ticker, "trade_date": rolling.index, SENTIMENT_FEATURE: rolling.values
        }))

    sentiment_feature_df = pd.concat(frames, ignore_index=True)
    dataset = dataset.merge(sentiment_feature_df, on=["ticker", "trade_date"], how="left")
    return dataset


def report_sentiment_availability(dataset: pd.DataFrame, sentiment_raw: pd.DataFrame) -> dict:
    """감성점수 특징이 실제로 검증 가능한 상태인지 확인한다. evaluate_sentiment_feature()로
    감성 데이터 범위에 맞춘 전용 폴드(make_time_folds_for_sentiment)의 커버리지를 재고,
    부족하면 simulate_sentiment_fold_growth()로 앞으로 몇 개월 뒤에 몇 개 폴드가 가능할지
    구조적으로 추정한다. 반환: {"verifiable": bool, "evaluation": {...}, "simulation": [...]}"""
    valid_count = int(dataset[SENTIMENT_FEATURE].notna().sum())
    log.info("감성점수 특징(%s) 유효 표본: %d건", SENTIMENT_FEATURE, valid_count)

    sentiment_eval = evaluate_sentiment_feature(dataset, verbose=True)
    usable_folds = sentiment_eval["nFolds"]
    log.info(
        "감성 전용 폴드(주 단위, make_time_folds_for_sentiment) 커버리지: %d/%d개 사용 가능 (기준: %d개 이상)",
        usable_folds, sentiment_eval.get("foldsAttempted", 0), MIN_SENTIMENT_FOLDS,
    )

    if usable_folds >= MIN_SENTIMENT_FOLDS:
        log.info("-> 검증 가능 - baseAucMean=%s, sentimentAucMean=%s",
                  sentiment_eval.get("baseAucMean"), sentiment_eval.get("sentimentAucMean"))
        return {"verifiable": True, "evaluation": sentiment_eval, "simulation": []}

    log.info("-> 데이터 부족으로 이번 회차는 검증 보류 (나머지 특징 검증/배포 모델 학습은 그대로 진행됨)")

    sim = simulate_sentiment_fold_growth(sentiment_raw)
    if sim:
        log.info("   [시뮬레이션] 현재 축적 페이스를 그대로 연장했을 때(AUC가 아니라 '폴드가 몇 개, "
                  "언제 만들어지는가'에 대한 구조적 추정):")
        for row in sim:
            log.info("     폴드 %d개 확보 예상 시점: %s (지금부터 약 %d일 후, 필요 감성기간 폭 약 %d일)",
                      row["targetFolds"], row["etaDate"], row["etaCalendarDaysFromNow"], row["neededSpanDays"])
    return {"verifiable": False, "evaluation": sentiment_eval, "simulation": sim}


def load_short_balance():
    """short_balance 테이블 (collect.py fetch_short_balance / backfill_short_balance.py가 채움).
    테이블이 아직 없으면(마이그레이션 전) 경고만 남기고 None - 공매도 특징 없이 학습을 계속한다."""
    try:
        with db.get_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT ticker, trade_date, short_ratio FROM short_balance")
            df = pd.DataFrame(cur.fetchall(), columns=["ticker", "trade_date", "short_ratio"])
            cur.close()
    except mysql.connector.errors.ProgrammingError as e:
        if e.errno != errorcode.ER_NO_SUCH_TABLE:
            raise
        log.warning("short_balance 테이블이 없어 공매도 특징 없이 학습합니다: %s", e)
        return None
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df["short_ratio"] = df["short_ratio"].astype(float)
    return df


def compute_short_feature(price_df: pd.DataFrame, short_df: pd.DataFrame) -> pd.DataFrame:
    """(ticker, trade_date, SHORT_FEATURE) - 거래일 D 값 = 그 종목 가격 거래일 기준 SHORT_LAG일 전 비중.
    가격 거래일에 먼저 맞춘 뒤 shift하므로 공매도 데이터가 빠진 날도 거래일 한 칸으로 센다. 없으면 NaN."""
    out = price_df[["ticker", "trade_date"]].drop_duplicates().sort_values(["ticker", "trade_date"])
    out = out.merge(short_df[["ticker", "trade_date", "short_ratio"]], on=["ticker", "trade_date"], how="left")
    out[SHORT_FEATURE] = out.groupby("ticker")["short_ratio"].shift(SHORT_LAG)
    return out.drop(columns=["short_ratio"])


def compute_features_for_ticker(g: pd.DataFrame, horizons) -> pd.DataFrame:
    """티커 하나의 시계열(날짜 오름차순)에 대해 지표 + 특징 + 기간별 미래수익률을 계산한다."""
    close = g["close_price"]
    volume = g["volume"]

    ma5 = close.rolling(5).mean()
    ma20 = close.rolling(20).mean()
    ma60 = close.rolling(60).mean()

    diff = close.diff()
    gain = diff.clip(lower=0)
    loss = (-diff).clip(lower=0)
    avg_gain = gain.rolling(14).mean()
    avg_loss = loss.rolling(14).mean()
    rsi = 100 - (100 / (1 + avg_gain / avg_loss))
    rsi = rsi.where(avg_loss != 0, 100.0)

    # Java의 emaSeries()는 adjust=False EMA(첫 값 = 첫 종가)와 동일
    ema_fast = close.ewm(span=12, adjust=False).mean()
    ema_slow = close.ewm(span=26, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=9, adjust=False).mean()
    macd_hist = macd_line - signal_line

    sma20 = close.rolling(20).mean()
    std20 = close.rolling(20).std(ddof=0)  # Java는 모표준편차(ddof=0) 사용
    bb_upper = sma20 + 2 * std20
    bb_lower = sma20 - 2 * std20
    bb_percent_b = (close - bb_lower) / (bb_upper - bb_lower)

    avg_volume20 = volume.rolling(20).mean()
    volume_ratio = volume / avg_volume20

    high_252 = close.rolling(HIGH52W_PERIOD).max()

    out = pd.DataFrame({
        "ticker": g["ticker"],
        "trade_date": g["trade_date"],
        "priceVsMa5": (close - ma5) / close,
        "ma5VsMa20": (ma5 - ma20) / ma20,
        "ma20VsMa60": (ma20 - ma60) / ma60,
        "rsiNorm": (rsi - 50) / 50,
        "macdHistNorm": macd_hist / close,
        "bbPercentB": bb_percent_b,
        "logVolumeRatio": np.log(volume_ratio.clip(lower=0.01)),
        "momentum90": close / close.shift(MOMENTUM_PERIOD) - 1,
        HIGH52W_FEATURE: close / high_252,
    })

    # 상대강도 계산용 원재료(종목 자체의 N일 수익률) - 아직 시장평균을 빼기 전이라
    # FEATURE_NAMES에는 넣지 않는다. 시장평균은 전 종목을 concat한 뒤에야 계산 가능
    # (build_dataset에서 처리).
    out["_return20"] = close / close.shift(REL_STRENGTH_PERIOD) - 1

    # 기간별 미래수익률 + 그 라벨이 실제로 참조하는 미래 날짜(target_date)
    # target_date는 폴드 분할 시 "학습 구간 라벨이 검증 구간 미래를 훔쳐보지 않게" purge하는 데 씀
    for h in horizons:
        future_close = close.shift(-h)
        out[f"fwd_return_{h}"] = (future_close - close) / close
        out[f"target_date_{h}"] = g["trade_date"].shift(-h)

    return out


def build_dataset(price_df: pd.DataFrame, horizons, macro_df: pd.DataFrame = None,
                   sentiment_df: pd.DataFrame = None, short_df: pd.DataFrame = None) -> pd.DataFrame:
    frames = []
    for ticker, g in price_df.groupby("ticker"):
        g = g.sort_values("trade_date").reset_index(drop=True)
        if len(g) < 65:  # MA60 + 여유
            continue
        frames.append(compute_features_for_ticker(g, horizons))

    if not frames:
        return pd.DataFrame()

    dataset = pd.concat(frames, ignore_index=True)

    # 거시 지표는 종목이 아니라 날짜 하나에 공통으로 적용되는 값이라 trade_date로 조인한다.
    # FEATURE_NAMES 기준 dropna보다 먼저 merge해야 한다 - ADOPT_MACRO_FEATURES=True일 때는
    # FEATURE_NAMES 자체에 macro 컬럼이 포함되므로, 그 전에 컬럼이 존재해야 아래 dropna가 동작한다.
    # (ADOPT_MACRO_FEATURES=False일 때는 macro 컬럼이 FEATURE_NAMES에 없으니 이 merge로 인해
    # baseline/기존 특징 학습 표본이 줄어들지 않는다 - ablation 비교 시에만 따로 dropna한다.)
    if macro_df is not None and not macro_df.empty:
        dataset = dataset.merge(macro_df, on="trade_date", how="left")

    # 상대강도: 라벨(label_rel_*)의 시장중앙값과 같은 날짜별 groupby 방식이지만, 특징이라
    # 평균(mean)을 쓴다. macro와 같은 이유로 FEATURE_NAMES dropna 전에 계산해야 한다.
    market_mean_return = dataset.groupby("trade_date")["_return20"].transform("mean")
    dataset[REL_STRENGTH_FEATURE] = dataset["_return20"] - market_mean_return
    dataset = dataset.drop(columns=["_return20"])

    if sentiment_df is not None:
        dataset = compute_sentiment_feature(dataset, sentiment_df)

    # 공매도 - 시차는 가격 거래일 기준이라 dropna로 행이 빠지기 전의 price_df로 계산해 붙인다
    if short_df is not None:
        dataset = dataset.merge(compute_short_feature(price_df, short_df), on=["ticker", "trade_date"], how="left")

    # 특징 컬럼에 inf/NaN 있는 행만 제거 (기간별 수익률 컬럼은 기간마다 결측 범위가 달라서 따로 처리)
    dataset[FEATURE_NAMES] = dataset[FEATURE_NAMES].replace([np.inf, -np.inf], np.nan)
    dataset = dataset.dropna(subset=FEATURE_NAMES)

    # 기간별로 절대/상대 라벨 생성
    # 상대라벨은 평균(mean) 대신 중앙값(median) 기준으로 비교한다.
    # 주식 수익률은 오른쪽 꼬리가 긴 분포라(가끔 나오는 대박 종목이 평균을 끌어올림),
    # 평균을 기준으로 삼으면 기간이 길어질수록 "평균보다 잘한 종목"이 점점 소수가 되어
    # 클래스 불균형이 커지고 베이스라인이 기간에 비례해 계속 올라가는 착시가 생긴다.
    # 중앙값은 정의상 위/아래가 항상 절반씩이라 기간과 무관하게 클래스가 균형을 유지한다.
    for h in horizons:
        col = f"fwd_return_{h}"
        dataset[f"label_abs_{h}"] = (dataset[col] > 0).astype(float)
        dataset.loc[dataset[col].isna(), f"label_abs_{h}"] = np.nan

        market_median = dataset.groupby("trade_date")[col].transform("median")
        dataset[f"label_rel_{h}"] = (dataset[col] > market_median).astype(float)
        dataset.loc[dataset[col].isna(), f"label_rel_{h}"] = np.nan

    return dataset


def dataset_for_horizon(dataset: pd.DataFrame, horizon: int, label_mode: str) -> pd.DataFrame:
    label_col = f"label_{'rel' if label_mode == 'relative' else 'abs'}_{horizon}"
    sub = dataset.dropna(subset=[label_col]).copy()
    sub["label"] = sub[label_col]
    sub["target_date"] = sub[f"target_date_{horizon}"]
    return sub


def make_time_folds(dataset: pd.DataFrame, n_folds: int):
    """시간순으로 n_folds+1개 구간 경계를 잡아 expanding-window 폴드를 만든다.
    폴드 k: train = 경계[k] 이전 전체, test = [경계[k], 경계[k+1]) 구간.
    뒤로 갈수록 학습 데이터가 누적되어 늘어난다 (미래 데이터를 학습에 쓰는 일은 없음)."""
    dates = np.sort(dataset["trade_date"].unique())
    n = len(dates)
    if n < (n_folds + 1) * 10:
        return []

    edges = [dates[min(int(n * i / (n_folds + 1)), n - 1)] for i in range(n_folds + 2)]
    edges[-1] = dates[-1] + np.timedelta64(1, "D")  # 마지막 구간이 끝날짜를 포함하도록

    folds = []
    for k in range(n_folds):
        folds.append((edges[k + 1], edges[k + 2]))
    return folds


def make_time_folds_for_sentiment(dataset_h: pd.DataFrame, feature_col: str = None,
                                   min_folds: int = 2, max_folds: int = None,
                                   target_fold_days: int = None) -> list:
    """감성점수처럼 아직 데이터가 희박한 특징 전용 폴드 분할.

    make_time_folds()는 5년치 전체 가격 데이터 기간을 기준으로 폴드를 나눠, 폴드
    하나의 폭이 "누적된 전체 히스토리 / (N_FOLDS+1)"로 정해진다 - 데이터가 쌓일수록
    이 폭 자체가 계속 넓어지므로(지금 약 4.5개월), 최근에야 도입된 감성분석처럼 며칠
    ~몇 주치밖에 없는 특징은 폴드 하나조차 못 채운다(실측: 0/10).

    이 함수는 feature_col이 유효한 값을 가진 행들의 "날짜 범위만" 가지고 폴드 경계를
    계산하고, 그 범위의 폭(target_fold_days 기준, 기본 2주)에 맞춰 폴드 개수를 스스로
    정한다 - 데이터가 짧으면 최소 min_folds개로 시작하고, 쌓일수록 max_folds개까지
    자동으로 늘어난다. 폴드 폭이 5년 전체가 아니라 감성 데이터 자체의 폭에 비례하므로,
    데이터가 쌓이는 속도만큼 폴드 개수도 비례해서 늘어난다(기존 방식의 "폴드 폭이
    계속 넓어지는" 문제가 없음).
    """
    feature_col = feature_col or SENTIMENT_FEATURE
    max_folds = max_folds or N_FOLDS
    target_fold_days = target_fold_days or SENTIMENT_TARGET_FOLD_DAYS

    valid_dates = np.sort(dataset_h.loc[dataset_h[feature_col].notna(), "trade_date"].unique())
    if len(valid_dates) == 0:
        return []

    span_days = (valid_dates[-1] - valid_dates[0]) / np.timedelta64(1, "D")
    n_folds = int(span_days // target_fold_days)
    n_folds = max(min_folds, min(n_folds, max_folds))

    n = len(valid_dates)
    if n < (n_folds + 1) * 2:  # 폴드 경계마다 최소 2개 날짜는 있어야 구간이 의미 있음
        return []

    edges = [valid_dates[min(int(n * i / (n_folds + 1)), n - 1)] for i in range(n_folds + 2)]
    edges[-1] = valid_dates[-1] + np.timedelta64(1, "D")

    return [(edges[k + 1], edges[k + 2]) for k in range(n_folds)]


def evaluate_sentiment_feature(dataset: pd.DataFrame, verbose: bool = True) -> dict:
    """감성점수 특징 전용 walk-forward 검증. make_time_folds_for_sentiment()로 나눈,
    감성 데이터 범위에 맞춘 좁은 폴드를 쓴다. purge 로직(학습 샘플의 라벨이 검증구간
    미래를 참조하면 제외)은 데이터 규모와 무관하게 기존과 동일하게 적용한다."""
    sub = dataset_for_horizon(dataset, FORWARD_DAYS, LABEL_MODE)
    folds = make_time_folds_for_sentiment(sub, SENTIMENT_FEATURE)

    if not folds:
        if verbose:
            log.info("감성 전용 폴드를 만들기엔 (라벨 지연 포함) 유효 표본의 날짜 범위가 부족합니다.")
        return {"nFolds": 0, "foldsAttempted": 0, "folds": [], "baseAucMean": None, "sentimentAucMean": None}

    fold_results = []
    for i, (train_end, test_end) in enumerate(folds, start=1):
        train_df = sub[sub["trade_date"] < train_end]
        test_df = sub[(sub["trade_date"] >= train_end) & (sub["trade_date"] < test_end)]

        # purge - 폴드 방식이 달라도 이 원칙은 그대로 지킨다
        train_df = train_df[train_df["target_date"] < train_end]

        train_df = train_df.dropna(subset=[SENTIMENT_FEATURE])
        test_df = test_df.dropna(subset=[SENTIMENT_FEATURE])

        if len(train_df) < MIN_FOLD_TRAIN or len(test_df) < MIN_FOLD_TEST:
            if verbose:
                log.info("  [감성 폴드 %d] 데이터 부족으로 스킵 (train=%d, test=%d)",
                          i, len(train_df), len(test_df))
            continue

        majority_class = train_df["label"].mode()[0]
        baseline_acc = float((test_df["label"] == majority_class).mean())
        _, _, base_acc, base_auc = _fit_eval(train_df, test_df, FEATURE_NAMES)
        _, _, sent_acc, sent_auc = _fit_eval(train_df, test_df, FEATURE_NAMES + [SENTIMENT_FEATURE])

        if verbose:
            log.info(
                "  [감성 폴드 %d] %s~%s train=%d test=%d | 베이스라인=%.3f | 기존특징AUC=%s | +감성AUC=%s",
                i, pd.Timestamp(train_end).date(), pd.Timestamp(test_end).date(),
                len(train_df), len(test_df), baseline_acc,
                round(base_auc, 3) if base_auc is not None else None,
                round(sent_auc, 3) if sent_auc is not None else None,
            )

        fold_results.append({
            "fold": i, "trainSize": len(train_df), "testSize": len(test_df),
            "baselineAccuracy": baseline_acc, "baseAuc": base_auc, "sentimentAuc": sent_auc,
        })

    def agg(key):
        vals = [f[key] for f in fold_results if f.get(key) is not None]
        return (float(np.mean(vals)), float(np.std(vals))) if vals else (None, None)

    base_auc_mean, base_auc_std = agg("baseAuc")
    sent_auc_mean, sent_auc_std = agg("sentimentAuc")

    return {
        "nFolds": len(fold_results), "foldsAttempted": len(folds), "folds": fold_results,
        "baseAucMean": base_auc_mean, "baseAucStd": base_auc_std,
        "sentimentAucMean": sent_auc_mean, "sentimentAucStd": sent_auc_std,
    }


def simulate_sentiment_fold_growth(sentiment_raw: pd.DataFrame) -> list:
    """실제 미래 데이터 없이, (1) 지금까지 관측된 감성 데이터 축적 밀도와 (2) 라벨이
    실제로 생기기까지 걸리는 지연(FORWARD_DAYS 영업일)을 근거로, 몇 개 폴드가 대략
    언제쯤 가능해질지 구조적으로만 추정한다. 미래 뉴스 내용은 알 수 없으니 AUC는 추정
    대상이 아니다 - "폴드가 몇 개, 대략 언제 만들어지는가"라는 구조적 질문에만 답한다."""
    if sentiment_raw.empty:
        return []

    observed_span = max((sentiment_raw["rec_date"].max() - sentiment_raw["rec_date"].min()).days, 1)
    observed_dates = sentiment_raw["rec_date"].dt.date.nunique()
    density = observed_dates / observed_span  # 현재 페이스: 달력일당 유효 관측일 비율

    # 영업일 -> 달력일 근사치. RiseProbabilityService.BUSINESS_TO_CALENDAR_DAYS와 같은 원칙(7/5).
    label_lag_days = int(round(FORWARD_DAYS * 7 / 5))

    results = []
    for target_folds in [2, 3, 4, 5]:
        needed_span = target_folds * SENTIMENT_TARGET_FOLD_DAYS
        needed_valid_dates = (target_folds + 1) * 2
        span_for_density = needed_valid_dates / density if density > 0 else needed_span
        needed_span = max(needed_span, span_for_density)
        eta_days = label_lag_days + needed_span
        eta_date = (pd.Timestamp.now().normalize() + pd.Timedelta(days=eta_days)).date()
        results.append({
            "targetFolds": target_folds,
            "neededSpanDays": int(round(needed_span)),
            "etaCalendarDaysFromNow": int(round(eta_days)),
            "etaDate": str(eta_date),
        })
    return results


def _fit_eval(train_df, test_df, feature_names):
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler
    from sklearn.metrics import accuracy_score, roc_auc_score

    X_train = train_df[feature_names].values
    y_train = train_df["label"].values
    X_test = test_df[feature_names].values
    y_test = test_df["label"].values

    scaler = StandardScaler()
    X_train_scaled = scaler.fit_transform(X_train)
    X_test_scaled = scaler.transform(X_test)

    model = LogisticRegression(max_iter=1000)
    model.fit(X_train_scaled, y_train)

    accuracy, auc = None, None
    if len(test_df) > 0 and len(set(y_test)) > 1:
        pred = model.predict(X_test_scaled)
        proba = model.predict_proba(X_test_scaled)[:, 1]
        accuracy = float(accuracy_score(y_test, pred))
        auc = float(roc_auc_score(y_test, proba))
    return model, scaler, accuracy, auc


def _fit_eval_candidate(train_df, test_df, extra_feature_names, enabled):
    """기존 FEATURE_NAMES(이미 non-null 보장됨)에 extra_feature_names를 더해 학습/평가한다.
    enabled=False거나 표본이 부족하면 (None, None) - 호출부가 이를 "이 후보는 이번엔
    검증 못 함"으로 해석한다."""
    if not enabled:
        return None, None
    train_c = train_df.dropna(subset=extra_feature_names)
    test_c = test_df.dropna(subset=extra_feature_names)
    if len(train_c) < MIN_FOLD_TRAIN or len(test_c) < MIN_FOLD_TEST:
        return None, None
    _, _, acc, auc = _fit_eval(train_c, test_c, FEATURE_NAMES + extra_feature_names)
    return acc, auc


def walk_forward_evaluate(dataset_h: pd.DataFrame, candidate_groups=None, verbose=True) -> dict:
    """여러 시점으로 나눠 반복 검증해서, 단일 split의 우연성을 줄인 평균 성능을 낸다.

    candidate_groups: {이름: (추가할 특징 컬럼 목록, 활성화 여부)} - 기존 FEATURE_NAMES에 각
    후보를 추가했을 때 AUC가 실제로 개선되는지 나란히 비교한다 (거시지표 ablation과 동일한
    원칙을 임의 개수의 후보로 일반화한 것 - macro/52주고가/상대강도/감성점수 전부 이 하나의
    메커니즘을 공유한다)."""
    candidate_groups = candidate_groups or {}
    dataset_h = dataset_h.sort_values("trade_date")
    no_volume_features = [f for f in FEATURE_NAMES if f != "logVolumeRatio"]

    folds = make_time_folds(dataset_h, N_FOLDS)
    if not folds:
        if verbose:
            log.warning("폴드를 만들기엔 거래일 수가 부족해 walk-forward 검증을 건너뜁니다.")
        return {
            "nFolds": 0, "folds": [],
            "candidates": {name: {"aucMean": None, "aucStd": None, "accuracyMean": None, "accuracyStd": None}
                           for name in candidate_groups},
        }

    fold_results = []
    for i, (train_end, test_end) in enumerate(folds, start=1):
        train_df = dataset_h[dataset_h["trade_date"] < train_end]
        test_df = dataset_h[(dataset_h["trade_date"] >= train_end) & (dataset_h["trade_date"] < test_end)]

        # purge: 학습 샘플의 라벨이 참조하는 미래 날짜(target_date)가 검증 구간 시작(train_end) 이후면
        # 검증 구간의 미래 정보를 이미 훔쳐본 셈이므로 학습에서 제외한다.
        # (예측 기간이 길수록 이 경계 근처 샘플이 많아져서, 안 걸러내면 기간이 길수록
        #  AUC가 실제 예측력과 무관하게 계속 좋아 보이는 착시가 생긴다.)
        before_purge = len(train_df)
        train_df = train_df[train_df["target_date"] < train_end]
        purged = before_purge - len(train_df)

        if len(train_df) < MIN_FOLD_TRAIN or len(test_df) < MIN_FOLD_TEST:
            if verbose:
                log.info("  [폴드 %d] 데이터 부족으로 스킵 (train=%d, test=%d)", i, len(train_df), len(test_df))
            continue

        majority_class = train_df["label"].mode()[0]
        baseline_acc = float((test_df["label"] == majority_class).mean())

        _, _, full_acc, full_auc = _fit_eval(train_df, test_df, FEATURE_NAMES)
        _, _, nv_acc, nv_auc = _fit_eval(train_df, test_df, no_volume_features)

        candidate_fold = {}
        for name, (extra_features, enabled) in candidate_groups.items():
            c_acc, c_auc = _fit_eval_candidate(train_df, test_df, extra_features, enabled)
            candidate_fold[name] = {"accuracy": c_acc, "auc": c_auc}

        if verbose:
            cand_log = " | ".join(
                f"{name}={round(v['auc'], 3) if v['auc'] is not None else None}"
                for name, v in candidate_fold.items()
            )
            log.info(
                "  [폴드 %d] train=%d(purge %d) test=%d | 베이스라인=%.3f | 거래량제외 auc=%s | "
                "거래량포함 auc=%s%s%s",
                i, len(train_df), purged, len(test_df), baseline_acc,
                round(nv_auc, 3) if nv_auc is not None else None,
                round(full_auc, 3) if full_auc is not None else None,
                " | " if cand_log else "", cand_log,
            )

        fold_results.append({
            "fold": i, "trainSize": len(train_df), "testSize": len(test_df),
            "baselineAccuracy": baseline_acc,
            "noVolumeAccuracy": nv_acc, "noVolumeAuc": nv_auc,
            "fullAccuracy": full_acc, "fullAuc": full_auc,
            "candidates": candidate_fold,
        })

    def agg(key):
        vals = [f[key] for f in fold_results if f.get(key) is not None]
        if not vals:
            return None, None
        return float(np.mean(vals)), float(np.std(vals))

    def agg_candidate(name, metric):
        vals = [f["candidates"][name][metric] for f in fold_results
                if f["candidates"].get(name, {}).get(metric) is not None]
        if not vals:
            return None, None
        return float(np.mean(vals)), float(np.std(vals))

    baseline_mean, baseline_std = agg("baselineAccuracy")
    nv_acc_mean, nv_acc_std = agg("noVolumeAccuracy")
    nv_auc_mean, nv_auc_std = agg("noVolumeAuc")
    full_acc_mean, full_acc_std = agg("fullAccuracy")
    full_auc_mean, full_auc_std = agg("fullAuc")

    candidates_summary = {}
    for name in candidate_groups:
        auc_mean, auc_std = agg_candidate(name, "auc")
        acc_mean, acc_std = agg_candidate(name, "accuracy")
        candidates_summary[name] = {
            "aucMean": auc_mean, "aucStd": auc_std,
            "accuracyMean": acc_mean, "accuracyStd": acc_std,
        }

    return {
        "nFolds": len(fold_results),
        "folds": fold_results,
        "baselineAccuracyMean": baseline_mean, "baselineAccuracyStd": baseline_std,
        "noVolumeAccuracyMean": nv_acc_mean, "noVolumeAccuracyStd": nv_acc_std,
        "noVolumeAucMean": nv_auc_mean, "noVolumeAucStd": nv_auc_std,
        "fullAccuracyMean": full_acc_mean, "fullAccuracyStd": full_acc_std,
        "fullAucMean": full_auc_mean, "fullAucStd": full_auc_std,
        "candidates": candidates_summary,
    }


def sweep_horizons(dataset: pd.DataFrame, horizons, label_mode: str, candidate_groups=None) -> dict:
    """예측 기간별로 walk-forward 검증을 돌려서 어느 기간이 그나마 신호가 있는지,
    그리고 각 후보 특징이 여러 기간에 걸쳐 일관되게 개선되는지 비교한다."""
    candidate_groups = candidate_groups or {}
    log.info("=" * 70)
    log.info("예측 기간 스윕 시작 (라벨 모드: %s, 기간 후보: %s, 후보 특징: %s)",
              label_mode, horizons, list(candidate_groups.keys()))
    log.info("=" * 70)

    rows = []
    for h in horizons:
        sub = dataset_for_horizon(dataset, h, label_mode)
        if len(sub) < MIN_SAMPLES:
            log.info("[%3d일] 샘플 부족(%d개)으로 스킵", h, len(sub))
            continue
        log.info("[%3d일] 샘플 %d개로 walk-forward 검증 중...", h, len(sub))
        summary = walk_forward_evaluate(sub, candidate_groups=candidate_groups, verbose=False)
        if summary["nFolds"] == 0:
            log.info("[%3d일] 유효 폴드 없음, 스킵", h)
            continue

        row = {
            "horizon": h,
            "samples": len(sub),
            "baselineAcc": summary["baselineAccuracyMean"],
            "noVolumeAuc": summary["noVolumeAucMean"],
            "fullAuc": summary["fullAucMean"],
        }
        for name, cand in summary["candidates"].items():
            row[f"{name}Auc"] = cand["aucMean"]
        rows.append(row)

        cand_str = " | ".join(
            f"{name}={round(row[name + 'Auc'], 3) if row.get(name + 'Auc') is not None else None}"
            for name in candidate_groups
        )
        log.info(
            "[%3d일] 베이스라인=%.3f | 거래량제외 AUC=%s | 거래량포함 AUC=%s%s%s",
            h, summary["baselineAccuracyMean"] or 0,
            round(summary["noVolumeAucMean"], 3) if summary["noVolumeAucMean"] else None,
            round(summary["fullAucMean"], 3) if summary["fullAucMean"] else None,
            " | " if cand_str else "", cand_str,
        )

    log.info("=" * 70)
    log.info("스윕 결과 요약 (AUC가 0.5보다 뚜렷이 높을수록 신호가 있다는 뜻)")
    for r in rows:
        extras = " | ".join(
            f"{name}={round(r[name + 'Auc'], 3) if r.get(name + 'Auc') is not None else 'N/A'}"
            for name in candidate_groups
        )
        log.info("  %3d일 | 샘플 %6d | 거래량포함 AUC=%s%s%s",
                  r["horizon"], r["samples"],
                  round(r["fullAuc"], 3) if r["fullAuc"] else None,
                  " | " if extras else "", extras)
    best = max(rows, key=lambda r: r["fullAuc"] or 0) if rows else None
    if best:
        log.info("가장 AUC가 높았던 기간(기존 특징 기준): %d일 (AUC=%.3f)", best["horizon"], best["fullAuc"] or 0)
        if (best["fullAuc"] or 0) < 0.52:
            log.info("주의: 최고 AUC도 0.52 미만이면 사실상 어느 기간을 골라도 유의미한 신호는 없다고 보는 게 맞음")
    log.info("=" * 70)

    return {"labelMode": label_mode, "results": rows}


def train_final_model(dataset_h: pd.DataFrame, walk_forward_summary: dict, horizon: int, label_mode: str) -> dict:
    """평가는 walk-forward/스윕으로 이미 끝냈으니, 실제 배포용 계수는 가진 데이터 전체로 학습한다."""
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler

    X = dataset_h[FEATURE_NAMES].values
    y = dataset_h["label"].values

    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(X)

    model = LogisticRegression(max_iter=1000)
    model.fit(X_scaled, y)

    return {
        "trainedAt": datetime.now(timezone.utc).isoformat(),
        "sampleCount": int(len(dataset_h)),
        "positiveRate": float(dataset_h["label"].mean()),
        "forwardDays": horizon,
        "labelMode": label_mode,
        "featureNames": FEATURE_NAMES,
        "featureMeans": scaler.mean_.tolist(),
        "featureStds": scaler.scale_.tolist(),
        "weights": model.coef_[0].tolist(),
        "bias": float(model.intercept_[0]),
        "holdoutAccuracy": walk_forward_summary.get("fullAccuracyMean"),
        "holdoutAuc": walk_forward_summary.get("fullAucMean"),
        "baselineAccuracy": walk_forward_summary.get("baselineAccuracyMean"),
        "noVolumeAccuracy": walk_forward_summary.get("noVolumeAccuracyMean"),
        "noVolumeAuc": walk_forward_summary.get("noVolumeAucMean"),
        "walkForwardFolds": walk_forward_summary.get("nFolds"),
    }


def horizon_model_path(horizon: int) -> str:
    """FORWARD_DAYS는 기존 호환을 위해 MODEL_OUTPUT_PATH(rise_model.json)를 그대로 쓰고,
    그 외 스윕 기간들은 기간을 파일명에 넣어 따로 저장한다 (rise_model_30d.json 식)."""
    model_dir = os.path.dirname(MODEL_OUTPUT_PATH) or "."
    return os.path.join(model_dir, f"rise_model_{horizon}d.json")


# 저장 최소 holdout AUC - Java AppProperties.minAucForHighlight(src/main/java/com/project/Chok/config/AppProperties.java)와 같은 값
MIN_AUC_TO_SAVE = 0.55


def passes_auc_gate(auc) -> bool:
    """holdout AUC가 기준 이상일 때만 True. None/NaN은 False (NaN 비교는 항상 False)."""
    return auc is not None and auc >= MIN_AUC_TO_SAVE


def train_and_save_horizon(dataset: pd.DataFrame, horizon: int, label_mode: str, output_path: str,
                            candidate_groups=None):
    """한 예측기간에 대해 walk-forward 검증 + 최종 모델 학습 + 저장까지 수행한다.
    샘플 부족, 유효 폴드 없음, holdout AUC 기준 미달이면 저장을 건너뛰고 (None, None)을 반환한다."""
    sub = dataset_for_horizon(dataset, horizon, label_mode)
    if len(sub) < MIN_SAMPLES:
        log.info("[%d일] 샘플 부족(%d개)으로 배포 모델 학습 스킵", horizon, len(sub))
        return None, None

    wf_summary = walk_forward_evaluate(sub, candidate_groups=candidate_groups, verbose=True)
    if wf_summary.get("nFolds", 0) == 0:
        log.info("[%d일] 유효 폴드 없음으로 배포 모델 학습 스킵", horizon)
        return None, None

    result = train_final_model(sub, wf_summary, horizon, label_mode)
    if not passes_auc_gate(result.get("holdoutAuc")):
        log.warning("[%d일] holdoutAuc=%s가 기준(%.2f) 미달이라 저장 안 함 - 기존 %s 유지",
                    horizon, result.get("holdoutAuc"), MIN_AUC_TO_SAVE, output_path)
        return None, wf_summary  # 검증 요약은 남긴다 - 미달 이유를 진단할 자료
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    log.info(
        "[%d일] 배포 모델 저장 완료: %s (샘플=%d, holdoutAuc=%s)",
        horizon, output_path, result["sampleCount"], result.get("holdoutAuc"),
    )
    return result, wf_summary


def main():
    log.info("=== 상승확률 모델 학습 시작 (라벨 모드: %s) ===", LABEL_MODE)
    price_df, universe = load_pit_price_history()
    log.info("가격 데이터 로드 완료 (point-in-time 유니버스, marcap): %d행, 종목 %d개",
             len(price_df), price_df["ticker"].nunique())

    market_df = load_market_indicators()
    macro_df = compute_macro_features(market_df) if not market_df.empty else None
    log.info("거시 지표 로드 완료: %d행", len(market_df))

    sentiment_raw = load_sentiment_scores()
    log.info("감성점수(OK 품질) 로드 완료: %d행", len(sentiment_raw))

    short_raw = load_short_balance()
    if short_raw is not None:
        log.info("공매도 잔고 로드 완료: %d행", len(short_raw))

    horizons = sorted(set(SWEEP_HORIZONS + [FORWARD_DAYS]))
    dataset = restrict_to_universe(build_dataset(price_df, horizons, macro_df, sentiment_raw, short_raw), universe, horizons)
    log.info("특징 계산 완료: %d행 (지표 계산 가능 + 그날 상위 %d 종목만)", len(dataset), PIT_TOP_N)
    if short_raw is not None and SHORT_FEATURE in dataset.columns and not short_raw.empty:
        log.info("공매도 특징 커버리지: 데이터셋 %.1f%% 행에 %s 있음 (공매도 원본 %s ~ %s)",
                 dataset[SHORT_FEATURE].notna().mean() * 100, SHORT_FEATURE,
                 f"{short_raw['trade_date'].min():%Y-%m-%d}", f"{short_raw['trade_date'].max():%Y-%m-%d}")

    if len(dataset) < MIN_SAMPLES:
        log.warning(
            "샘플 수(%d)가 최소 기준(%d)에 못 미쳐 학습을 건너뜁니다. "
            "데이터가 더 쌓인 뒤 다시 시도하세요. (기존 모델 파일은 그대로 둡니다)",
            len(dataset), MIN_SAMPLES
        )
        sys.exit(0)

    log.info("=" * 70)
    # 감성점수는 전용 로직(evaluate_sentiment_feature, make_time_folds_for_sentiment)으로만
    # 검증한다 - 아래 일반 candidate_groups 메커니즘(make_time_folds() 기반, 5년 전체 폴드
    # 구조)은 감성 데이터처럼 최근 극히 일부 기간에만 몰린 특징에는 구조적으로 안 맞는다.
    sentiment_report = report_sentiment_availability(dataset, sentiment_raw)
    log.info("=" * 70)

    # 후보 ablation 그룹 - 이미 채택된 것(ADOPT_*=True)은 full==candidate라 비교가
    # 무의미하므로 자동으로 건너뛴다 (거시지표 때와 동일한 원칙). sentiment는 위 전용
    # 로직으로 이미 검증했으므로 여기엔 포함하지 않는다.
    candidate_groups = {
        "macro": (MACRO_FEATURE_NAMES,
                  (not ADOPT_MACRO_FEATURES) and all(c in dataset.columns for c in MACRO_FEATURE_NAMES)),
        "high52w": ([HIGH52W_FEATURE], (not ADOPT_HIGH52W) and HIGH52W_FEATURE in dataset.columns),
        "relStrength": ([REL_STRENGTH_FEATURE],
                         (not ADOPT_REL_STRENGTH) and REL_STRENGTH_FEATURE in dataset.columns),
        "high52w+relStrength": (
            [HIGH52W_FEATURE, REL_STRENGTH_FEATURE],
            (not ADOPT_HIGH52W) and (not ADOPT_REL_STRENGTH)
            and HIGH52W_FEATURE in dataset.columns and REL_STRENGTH_FEATURE in dataset.columns,
        ),
        "short": ([SHORT_FEATURE], (not ADOPT_SHORT) and SHORT_FEATURE in dataset.columns),
    }

    sweep_result = sweep_horizons(dataset, horizons, LABEL_MODE, candidate_groups)

    log.info("=== 기간별 배포 모델 학습 시작 (기간 %d개: %s) ===", len(horizons), horizons)
    deploy_wf_summary, deploy_saved = None, False
    saved_count, skipped_count = 0, 0
    for h in horizons:
        output_path = MODEL_OUTPUT_PATH if h == FORWARD_DAYS else horizon_model_path(h)
        result, wf_summary = train_and_save_horizon(dataset, h, LABEL_MODE, output_path, candidate_groups)
        if result is None:
            skipped_count += 1
        else:
            saved_count += 1
        if h == FORWARD_DAYS:
            deploy_wf_summary, deploy_saved = wf_summary, result is not None

    log.info(
        "=== 기간별 모델 학습 완료: %d개 저장, %d개 스킵 (전체 %d개 기간) ===",
        saved_count, skipped_count, len(horizons)
    )
    if not deploy_saved:
        log.error("기본 배포 기간(%d일) 모델은 저장되지 않았습니다(샘플·폴드 부족 또는 AUC 기준 미달) - 기존 rise_model.json은 그대로 둡니다.", FORWARD_DAYS)
    else:
        full_auc = deploy_wf_summary.get("fullAucMean")
        log.info("=" * 70)
        log.info("배포 기간(%d일) 기준 ablation 결과: 기존특징 AUC=%s",
                  FORWARD_DAYS, round(full_auc, 4) if full_auc is not None else None)
        for name, cand in deploy_wf_summary.get("candidates", {}).items():
            auc = cand.get("aucMean")
            if auc is None:
                log.info("  %s: 검증 불가(비활성 또는 표본 부족)", name)
                continue
            delta = auc - full_auc if full_auc is not None else None
            log.info("  %s 추가 AUC=%.4f (%s%.4f)", name, auc,
                      "+" if (delta is not None and delta >= 0) else "", delta if delta is not None else 0.0)
        sent_auc = sentiment_report["evaluation"].get("sentimentAucMean")
        if sent_auc is None:
            log.info("  sentiment: 검증 불가(전용 폴드 커버리지 부족 - 위 시뮬레이션 결과 참고)")
        else:
            base_auc = sentiment_report["evaluation"].get("baseAucMean")
            delta = sent_auc - base_auc if base_auc is not None else None
            log.info("  sentiment 추가 AUC=%.4f (%s%.4f, 전용 폴드 %d개 기준)", sent_auc,
                      "+" if (delta is not None and delta >= 0) else "",
                      delta if delta is not None else 0.0, sentiment_report["evaluation"]["nFolds"])
        log.info("=" * 70)

    detail_path = os.path.join(os.path.dirname(MODEL_OUTPUT_PATH) or ".", "walk_forward_detail.json")
    with open(detail_path, "w", encoding="utf-8") as f:
        json.dump({"deployHorizon": deploy_wf_summary, "sweep": sweep_result,
                    "sentimentReport": sentiment_report}, f, ensure_ascii=False, indent=2)
    log.info("검증 상세 결과 저장: %s", detail_path)


if __name__ == "__main__":
    main()

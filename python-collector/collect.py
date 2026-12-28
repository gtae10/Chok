import datetime
import os
import time
from zoneinfo import ZoneInfo
import logging
import FinanceDataReader as fdr
import numpy as np
import pandas as pd
import config
import krx_guard
import krx_openapi
from db import upsert_stock, last_top_n_stocks, max_price_date, insert_price_rows, upsert_market_indicator_rows, update_issuance_rows, update_dart_rows, upsert_short_rows, max_short_trade_date, price_dates_since

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def get_top_n_stocks(n=None, day_rows=None):
    """시총 상위 n종목. day_rows = 그날 Open API 전 종목(krx_openapi.fetch_day). 없으면(새로 받은 날이 없거나
    API 실패) DB에 저장된 직전 시총 상위를 그대로 쓴다. FDR StockListing은 2026-12 404·오류로 못 쓴다 (D38)."""
    n = n or config.TOP_N_STOCKS
    if not day_rows:
        logger.warning("새 시총 자료 없음 - DB에 저장된 직전 시총 상위 종목을 그대로 쓴다")
        return last_top_n_stocks(n)
    top_stocks = sorted(day_rows, key=lambda r: r["market_cap"], reverse=True)[:n]
    today = datetime.datetime.now().strftime("%Y%m%d")
    for s in top_stocks:
        upsert_stock(s["ticker"], s["name"], s["market"], s["market_cap"], today)
    logger.info(f"시가총액 상위 {len(top_stocks)}개 종목 확보 완료")
    return top_stocks


KST = ZoneInfo("Asia/Seoul")
MARKET_CLOSE_CONFIRMED = datetime.time(16, 0)  # KRX 15:30 마감 + 여유


def confirmed_until(now=None) -> pd.Timestamp:
    """이 날짜 '미만'의 일봉만 확정 종가다. 장 마감 전에 수집하면 오늘 행이 장중 가격으로 저장되고,
    그걸로 분석·성과 진입가가 기록된다(2026-09-15 코웨이 진입가 102,000원 vs 확정 종가 100,900원).
    Docker 컨테이너가 UTC여도 한국 시각으로 판단한다."""
    now = now or datetime.datetime.now(KST)
    cutoff = now.date() + datetime.timedelta(days=1) if now.time() >= MARKET_CLOSE_CONFIRMED else now.date()
    return pd.Timestamp(cutoff)


PRICE_CATCHUP_DAYS = 30  # 마지막 저장일이 이보다 오래돼도 최근 30일만 채운다 (날짜당 호출 2번)


def price_days(last_saved, until: pd.Timestamp):
    """last_saved 다음날부터 확정일(until 미만)까지 평일. 휴장일은 API가 빈 목록을 준다."""
    floor = (until - pd.Timedelta(days=PRICE_CATCHUP_DAYS)).date()
    start = max(last_saved + datetime.timedelta(days=1), floor) if last_saved else floor
    return [d.date() for d in pd.bdate_range(start, until - pd.Timedelta(days=1))]


def fetch_open_api_days(days):
    """{날짜: 전 종목 행}. 실패하면 거기서 멈춘다 (뒤 날짜만 저장되면 앞 날짜가 영영 빠지므로)."""
    fetched = {}
    for d in days:
        try:
            rows = krx_openapi.fetch_day(d)
        except krx_openapi.OpenApiError as e:
            logger.error(f"KRX Open API 시세 실패 - {d}부터 다음 실행에 다시: {e}")
            break
        if rows:
            fetched[d] = rows
    return fetched


# 종목별이 아닌, 그날 전체 시장에 공통으로 적용되는 거시 지표.
# FDR로 안정적으로 얻을 수 있는 것만 채택 (PER/PBR/배당수익률은 FDR 미제공, pykrx는
# KRX_ID/KRX_PW 로그인 필요, 네이버 시세 페이지는 Next.js 리뉴얼로 정적 스크래핑 불가해 제외).
# 지수는 Yahoo로 받는다 - FDR 0.9.211부터 'KS11'·'KQ11'을 KRX 웹(KrxIndexReader)으로 보내서 krx_guard(D36)에 막힌다.
# Yahoo 값은 기존 저장분과 5년(1,249일) 동안 같다 (2026-12-28 확인). 출처 접두어를 꼭 붙인다.
MARKET_INDEX_SYMBOLS = {
    "kospi_close": "YAHOO:^KS11",
    "kosdaq_close": "YAHOO:^KQ11",
    "usd_krw_close": "USD/KRW",
}


def fetch_market_indicators():
    """KOSPI/KOSDAQ 지수, 원/달러 환율의 일별 종가를 수집해 market_indicators에 저장한다."""
    days = config.PRICE_HISTORY_DAYS
    end_date = datetime.datetime.now().strftime("%Y-%m-%d")
    start_date = (datetime.datetime.now() - datetime.timedelta(days=days)).strftime("%Y-%m-%d")

    series = {}
    for column, symbol in MARKET_INDEX_SYMBOLS.items():
        try:
            df = fdr.DataReader(symbol, start_date, end_date)
            series[column] = df["Close"]
        except Exception as e:
            logger.error(f"거시 지표 조회 실패 ({symbol}): {e}")

    if not series:
        logger.warning("거시 지표를 하나도 가져오지 못해 저장을 건너뜁니다.")
        return 0

    merged = pd.DataFrame(series)
    merged = merged[merged.index < confirmed_until()]  # 가격 일봉과 같은 확정 종가 규칙(D6) - 장중 지수 저장 방지
    rows = [
        {"date": date.strftime("%Y-%m-%d"), **{
            # 한 지수만 실패해도 upsert의 %(컬럼)s 자리가 비지 않게 전체 키를 채운다(없으면 None) - 그날 다른 지표까지 통째 누락 방지
            col: (float(row[col]) if col in series and pd.notna(row.get(col)) else None) for col in MARKET_INDEX_SYMBOLS
        }}
        for date, row in merged.iterrows()
    ]

    upsert_market_indicator_rows(rows)
    logger.info(f"거시 지표 저장 완료: {len(rows)}일치 ({', '.join(series.keys())})")
    return len(rows)


ISSUANCE_LOOKBACK = 252  # 영업일, 약 1년


def compute_issuance(marcap: pd.DataFrame, tickers) -> dict:
    """순발행 = log(N_t / N_t-252), N = 시가총액 / 수정종가지수. 태그 ISSUANCE_TOP20용.
    experiment_size_turnover_issuance.py의 issuance252와 같은 정의 - 상장주식수를 그대로 쓰면
    액면분할 때 수십 배로 튀므로, 분할에 연속인 수정종가(등락률 누적곱)로 나눈다.
    이력이 252영업일보다 짧은 종목은 빠진다(신규상장 등)."""
    m = marcap[marcap["Code"].isin(tickers)].sort_values(["Code", "Date"])
    out = {}
    for code, g in m.groupby("Code"):
        if len(g) <= ISSUANCE_LOOKBACK:
            continue
        cp = (1 + g["ChangesRatio"].fillna(0) / 100).cumprod()
        n = (g["Marcap"] / cp).to_numpy()
        if n[-1] > 0 and n[-1 - ISSUANCE_LOOKBACK] > 0:
            out[code] = float(np.log(n[-1] / n[-1 - ISSUANCE_LOOKBACK]))
    return out


def load_recent_marcap() -> pd.DataFrame:
    """작년·올해 marcap(전 종목 일별 시세·시총). 학습용 캐시를 같이 쓰고, 빠진 거래일은 Open API로 덧붙인다."""
    from train_model import ensure_marcap_files, MARCAP_DIR
    year = datetime.datetime.now().year
    ensure_marcap_files([year - 1, year])
    cols = ["Date", "Code", "Open", "High", "Low", "Close", "Volume", "Marcap", "ChangesRatio"]
    return pd.concat([pd.read_parquet(f"{MARCAP_DIR}/marcap-{y}.parquet", columns=cols)
                      for y in (year - 1, year)], ignore_index=True)


def update_issuance(tickers, marcap):
    values = compute_issuance(marcap, set(tickers))
    update_issuance_rows(values)
    logger.info(f"순발행 갱신: {len(values)}/{len(tickers)} 종목 (marcap 기준일 {marcap['Date'].max():%Y-%m-%d})")


BACKFILL_DAYS = 365  # 새로 상위 100에 든 종목은 지난 1년치 시세를 한 번 채운다


def backfill_rows(marcap: pd.DataFrame, tickers, existing: set, since: datetime.date) -> list:
    """marcap에서 tickers의 since 이후 행 중 DB에 없는 (종목, 날짜)만 price_history 행으로 만든다.
    값은 Open API 시세와 같은 KRX 원본(수정주가 아님)이라 이어 붙여도 기준이 같다."""
    m = marcap[marcap["Code"].isin(tickers) & (marcap["Date"] >= pd.Timestamp(since))]
    m = m.dropna(subset=["Open", "High", "Low", "Close", "Volume"])
    m = m[m["Close"] > 0]   # 거래정지일
    return [{"ticker": r.Code, "date": r.Date.date().isoformat(), "open": int(r.Open), "high": int(r.High),
             "low": int(r.Low), "close": int(r.Close), "volume": int(r.Volume)}
            for r in m.itertuples() if (r.Code, r.Date.date()) not in existing]


def backfill_new_tickers(tickers, marcap):
    """상위 100에는 들어온 날부터만 시세가 쌓여, 새로 든 종목은 이동평균처럼 과거가 필요한 지표가 몇 주 비었다.
    지난 1년치 중 빠진 날을 이미 받아 둔 marcap에서 채운다 (API 호출 없음). 이미 다 있으면 아무것도 안 한다."""
    since = datetime.date.today() - datetime.timedelta(days=BACKFILL_DAYS)
    rows = backfill_rows(marcap, set(tickers), price_dates_since(tickers, since), since)
    insert_price_rows(rows)
    if rows:
        logger.info(f"새 종목 과거 시세 채움: {len({r['ticker'] for r in rows})}종목 {len(rows)}행 ({since} 이후 빠진 날)")


DART_LOOKBACK_DAYS = 60  # 달력일. 태그 창 20거래일을 넉넉히 덮는다
DART_BUNDLES = {"buyback": {"buyback", "cancel"}, "dilution": {"rights_offering", "convertible"}}  # PROJECT_PLAN D21


def tag_event(report_nm: str):
    """공시 제목 -> 태그 묶음 "buyback"(DART_BUYBACK) / "dilution"(DART_DILUTION) / None.
    정정 공시는 classify가 거르고(최초만), 자회사 공시("자회사의 주요경영사항")는 그 종목의 사건이 아니라 뺀다."""
    from experiment_dart_events import classify
    if "자회사" in report_nm:
        return None
    ev = classify(report_nm)
    return next((b for b, evs in DART_BUNDLES.items() if ev in evs), None)


def _dart_latest(key, corp_code, bgn, today, stats):
    """한 종목의 B·I 공시를 bgn~today 조회해 묶음별 최신 접수일(오늘 접수분 제외)을 돌려준다. 실패하면 None.
    오늘 접수분을 빼는 이유: 태그는 다음 거래일부터 붙고, 오늘 것으로 덮으면 그 전 사건이 하루 사라진다."""
    from experiment_dart_events import PBLNTF_TYPES
    from fundamentals_dart import _get
    found = {}
    for ty in PBLNTF_TYPES:
        page = 1
        while True:
            j = _get("list.json", {"crtfc_key": key, "corp_code": corp_code, "bgn_de": bgn, "end_de": today,
                                   "pblntf_ty": ty, "page_no": page, "page_count": 100}, stats)
            if j is None:
                return None
            for x in j.get("list", []):  # 013(조회 결과 없음)이면 list가 없다
                b, d = tag_event(x["report_nm"]), x["rcept_dt"]
                if b and d < today:
                    found[b] = max(found.get(b, d), d)
            if page >= int(j.get("total_page", 1)):
                break
            page += 1
    return found


def update_dart_events(tickers):
    """종목마다 최근 DART_LOOKBACK_DAYS일 공시를 조회해 stocks.dart_*_dt(묶음별 최신 접수일)와 dart_checked_dt(오늘)를 갱신.
    사건이 없으면 날짜 null = 확인했고 없음. 조회 실패 종목은 갱신하지 않아 checked_dt가 오늘이 아니게 남고,
    TagService는 그 종목을 미확인으로 보고 태그를 판정하지 않는다."""
    from experiment_dart_events import api_key, corp_codes
    from fundamentals_dart import DartStop
    try:
        key = api_key()
    except SystemExit:  # 키가 없으면 SystemExit - except Exception에 안 잡혀 수집 전체가 죽으므로 여기서 잡는다
        logger.warning("DART API 키(DART_API_KEY 또는 chok.dart.api-key)가 없어 공시 갱신을 건너뜁니다.")
        return 0
    codes = corp_codes(key)
    missing = [t for t in tickers if t not in codes]
    if missing:  # 우선주는 원래 없음. 신규 상장이면 data/dart/CORPCODE.xml 을 지워 다시 받는다
        logger.warning(f"DART 고유번호 없음 {len(missing)}종목(미확인으로 남음): {missing[:10]}")
    today = datetime.datetime.now(KST).date()
    bgn = (today - datetime.timedelta(days=DART_LOOKBACK_DAYS)).strftime("%Y%m%d")
    iso = lambda d: d and f"{d[:4]}-{d[4:6]}-{d[6:]}"
    stats, rows = {"calls": 0, "fails": 0}, []
    try:
        for t in tickers:
            found = _dart_latest(key, codes[t], bgn, today.strftime("%Y%m%d"), stats) if t in codes else None
            if found is not None:
                rows.append((iso(found.get("buyback")), iso(found.get("dilution")), today.isoformat(), t))
    except DartStop as e:
        logger.warning(f"DART 키·한도 문제로 공시 갱신 중단 ({e}) - 이미 조회한 {len(rows)}종목만 저장, 나머지는 미확인")
    finally:  # 예상 밖 예외에도 이미 조회한 종목은 저장한다 (예외는 그대로 올라감)
        update_dart_rows(rows)
    logger.info(f"DART 공시 갱신 {len(rows)}/{len(tickers)} (API 호출 {stats['calls']}회, 실패 {stats['fails']}회)")
    return len(rows)


SHORT_MAX_BACKFILL_DAYS = 60  # 달력일. 마지막 저장일 다음날부터 메우되, 아무리 오래 비어도 이만큼만 거슬러 간다
SHORT_STALE_DAYS = 7  # 최신 저장일이 이보다 오래되면 KRX 로그인/pykrx 문제로 보고 ERROR


def short_fetch_dates(last_saved, today):
    """공매도 잔고를 받아야 할 평일 목록: last_saved 다음날 ~ today, 최대 SHORT_MAX_BACKFILL_DAYS일 전까지.
    KRX는 T+2에 공개하므로 최근 이틀은 빈 응답이 정상이고, 다음 실행 때 다시 시도된다."""
    floor = today - datetime.timedelta(days=SHORT_MAX_BACKFILL_DAYS)
    start = max(last_saved + datetime.timedelta(days=1), floor) if last_saved else floor
    days = (today - start).days + 1
    return [d for d in (start + datetime.timedelta(days=i) for i in range(days)) if d.weekday() < 5]


def fetch_short_rows_for_date(stock, day, tickers):
    """하루치 전 종목 공매도 잔고 비중(%) - 날짜당 시장별 요청 1번. 0은 '공매도 없음'이라 그대로 둔다."""
    rows = []
    for market in ("KOSPI", "KOSDAQ"):
        df = stock.get_shorting_balance_by_ticker(day.strftime("%Y%m%d"), market)
        if df is None or df.empty or "비중" not in df.columns:
            continue  # 휴장일이거나 아직 미공개(T+2)
        ratios = df["비중"].dropna()
        rows += [(t, day.isoformat(), round(float(v), 4)) for t, v in ratios.items() if t in tickers]
    return rows


def _drop_pykrx_root_logs(record):
    """pykrx는 조회 실패(미공개 날짜 포함) 때 root에 logging.info(args, kwargs)를 잘못된 포맷으로 남겨
    '--- Logging error ---' 트레이스가 찍힌다. 실패 여부는 우리가 직접 판단하므로 그 기록만 버린다."""
    return "pykrx" not in record.pathname


def fetch_short_balance(tickers):
    """마지막 저장일 다음날부터 오늘까지 날짜별로 KRX(pykrx) 공매도 잔고 비중을 받아 short_balance에 저장한다.
    tickers(상위 N 유니버스)만 남긴다. 어느 날짜에서 실패하면 그 뒤는 받지 않는다 - 중간이 비면
    MAX(trade_date)가 앞서 나가 그 구멍이 다시 안 메워지기 때문."""
    if not (os.environ.get("KRX_ID") and os.environ.get("KRX_PW")):
        logger.warning("KRX_ID / KRX_PW 환경변수가 없어 공매도 잔고 수집을 건너뜁니다.")
        return 0
    if krx_guard.offline_reason():
        logger.error(f"공매도 잔고 수집 건너뜀: {krx_guard.offline_reason()}")
        return 0
    from pykrx import stock  # 로그인 정보가 있을 때만 불러온다
    logging.getLogger().addFilter(_drop_pykrx_root_logs)

    today = datetime.datetime.now(KST).date()
    dates = short_fetch_dates(max_short_trade_date(), today)
    wanted, total, saved_dates = set(tickers), 0, []
    for day in dates:
        try:
            rows = fetch_short_rows_for_date(stock, day, wanted)
        except Exception as e:
            logger.error(f"{day} 공매도 잔고 조회 실패, 이후 날짜는 다음 실행에서 다시 받습니다: {e}")
            break
        if rows:
            upsert_short_rows(rows)
            total += len(rows)
            saved_dates.append(day)
    report_short_freshness(today, total, saved_dates, dates)
    return total


def report_short_freshness(today, total, saved_dates, tried_dates):
    latest = max_short_trade_date()
    if latest is None or (today - latest).days > SHORT_STALE_DAYS:
        logger.error(f"공매도 잔고가 오래됨: 최신 저장일 {latest} (오늘 {today}). KRX 로그인/pykrx 문제가 의심됩니다.")
        return
    covered = f"{saved_dates[0]} ~ {saved_dates[-1]}, {len(saved_dates)}일" if saved_dates else "새 날짜 없음"
    tried = f"{tried_dates[0]} ~ {tried_dates[-1]}" if tried_dates else "없음"
    logger.info(f"공매도 잔고 저장 완료: {total}행 ({covered}, 조회 범위 {tried}, 최신 저장일 {latest})")


def run():
    logger.info("=== 시세 수집 시작 ===")
    start = datetime.datetime.now()

    try:
        if os.environ.get("CHOK_KRX_OFFLINE") == "1":
            logger.error("KRX 시세 수집 건너뜀: CHOK_KRX_OFFLINE=1")
            fetched = {}
        else:
            fetched = fetch_open_api_days(price_days(max_price_date(), confirmed_until()))
        top_stocks = get_top_n_stocks(day_rows=fetched[max(fetched)] if fetched else None)
        total = len(top_stocks)
        tickers = {s["ticker"] for s in top_stocks}
        # 새로 들어온 종목의 과거 1년치는 아래 backfill_new_tickers가 marcap에서 채운다
        for d, rows in sorted(fetched.items()):
            insert_price_rows([{**r, "date": d.isoformat()} for r in rows if r["ticker"] in tickers])
        processed = len(tickers & {r["ticker"] for r in fetched[max(fetched)]}) if fetched else 0
        logger.info(f"시세 저장: {', '.join(map(str, sorted(fetched))) or '새 날짜 없음'}")

        marcap = None
        try:
            marcap = load_recent_marcap()
            update_issuance([s["ticker"] for s in top_stocks], marcap)
        except Exception as e:
            logger.error(f"순발행 갱신 실패 (종목 시세는 정상 수집됨, 이전 값 유지): {e}")

        if marcap is not None:
            try:
                backfill_new_tickers([s["ticker"] for s in top_stocks], marcap)
            except Exception:
                logger.exception("새 종목 과거 시세 채우기 실패 (오늘 시세는 정상 수집됨, 다음 실행에서 다시)")

        try:
            fetch_market_indicators()
        except Exception as e:
            logger.error(f"거시 지표 수집 실패 (종목 시세는 정상 수집됨): {e}")

        try:
            fetch_short_balance([s["ticker"] for s in top_stocks])
        except Exception:
            logger.exception("공매도 잔고 수집 실패 (종목 시세는 정상 수집됨)")

        try:
            update_dart_events([s["ticker"] for s in top_stocks])
        except Exception:
            logger.exception("DART 공시 갱신 실패 (종목 시세는 정상 수집됨, 이전 값 유지 = 오늘은 미확인)")

        try:
            from forward_signals import record
            record(top_stocks)
        except Exception:
            logger.exception("G단계 신호 기록 실패 (종목 시세는 정상 수집됨)")

        elapsed = (datetime.datetime.now() - start).seconds
        logger.info(f"=== 시세 수집 완료: {processed}/{total} 종목 ({elapsed}초) ===")
        return processed

    except Exception as e:
        logger.exception("시세 수집 중 오류 발생")
        raise


if __name__ == "__main__":
    run()
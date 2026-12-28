import random
import time
import mysql.connector
from mysql.connector import pooling
from contextlib import contextmanager
import config

_pool = None

DEADLOCK_ERRNO = 1213  # "Deadlock found when trying to get lock; try restarting transaction"


def retry_on_deadlock(func):
    """10개 스레드가 동시에 price_history/stocks에 벌크 insert를 하다 보니
    InnoDB 데드락이 종종 발생한다 - MySQL이 권장하는 대로 트랜잭션을 재시도한다."""
    def wrapper(*args, **kwargs):
        attempts = 8
        for attempt in range(attempts):
            try:
                return func(*args, **kwargs)
            except mysql.connector.errors.InternalError as e:
                if e.errno == DEADLOCK_ERRNO and attempt < attempts - 1:
                    time.sleep(random.uniform(0.1, 0.3) * (attempt + 1))  # 지터: 스레드들이 같은 타이밍에 재충돌하지 않게
                    continue
                raise
    return wrapper

def get_pool():
    global _pool
    if _pool is None:
        _pool = pooling.MySQLConnectionPool(
            pool_name="chok_pool",
            pool_size=10,  # collect.py의 ThreadPoolExecutor(max_workers=10)와 맞춤 - 낮으면 동시 insert 시 pool exhausted
            host=config.DB_HOST,
            port=config.DB_PORT,
            database=config.DB_NAME,
            user=config.DB_USER,
            password=config.DB_PASSWORD,
            charset="utf8mb4"
        )
    return _pool

@contextmanager
def get_conn():
    conn = get_pool().get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

@retry_on_deadlock
def upsert_stock(ticker, name, market, market_cap, base_date):
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            """INSERT INTO stocks (ticker, name, market, market_cap, base_date)
               VALUES (%s, %s, %s, %s, %s)
               ON DUPLICATE KEY UPDATE
                 name=VALUES(name), market=VALUES(market),
                 market_cap=VALUES(market_cap), base_date=VALUES(base_date)""",
            (ticker, name, market, market_cap, base_date)
        )
        cur.close()

def stored_closes(ticker, since):
    """{거래일: 종가} - 새로 받은 KRX 시세가 저장된 값과 같은지(수정주가 기준이 그대로인지) 비교용."""
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT trade_date, close_price FROM price_history WHERE ticker = %s AND trade_date >= %s",
                    (ticker, since))
        rows = dict(cur.fetchall())
        cur.close()
    return rows

def price_dates_since(tickers, since):
    """{(종목, 거래일)} - since 이후 price_history에 이미 있는 행. 새 종목 과거 시세 채우기에서 겹치지 않게 쓴다."""
    tickers = list(tickers)
    if not tickers:
        return set()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT ticker, trade_date FROM price_history WHERE trade_date >= %s "
                    f"AND ticker IN ({', '.join(['%s'] * len(tickers))})", (since, *tickers))
        rows = set(cur.fetchall())
        cur.close()
    return rows


def last_top_n_stocks(n):
    """직전 상위 목록(가장 최근 base_date) 중 시총 상위 n개 - 분석 쪽(StockRepository)과 같은 집합.
    시총 0인 행은 장중 목록에서 잘못 들어온 것."""
    with get_conn() as conn:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT ticker, name, market, market_cap FROM stocks "
                    "WHERE market_cap > 0 AND base_date = (SELECT MAX(base_date) FROM stocks) "
                    "ORDER BY market_cap DESC LIMIT %s", (n,))
        rows = cur.fetchall()
        cur.close()
    return rows

@retry_on_deadlock
def upsert_market_indicator_rows(rows):
    if not rows:
        return
    with get_conn() as conn:
        cur = conn.cursor()
        cur.executemany(
            """INSERT INTO market_indicators (trade_date, kospi_close, kosdaq_close, usd_krw_close)
               VALUES (%(date)s, %(kospi_close)s, %(kosdaq_close)s, %(usd_krw_close)s)
               ON DUPLICATE KEY UPDATE
                 kospi_close=COALESCE(VALUES(kospi_close), kospi_close),
                 kosdaq_close=COALESCE(VALUES(kosdaq_close), kosdaq_close),
                 usd_krw_close=COALESCE(VALUES(usd_krw_close), usd_krw_close)""",
            # COALESCE: 한 지표 조회가 실패하면 None이 오는데, 그대로 덮으면 5년치가 NULL이 된다 (2026-12 노트북 DB에서 실제로 1,359행)
            rows
        )
        cur.close()

@retry_on_deadlock
def insert_price_rows(rows):
    if not rows:
        return
    with get_conn() as conn:
        cur = conn.cursor()
        cur.executemany(
            """INSERT INTO price_history
               (ticker, trade_date, open_price, high_price, low_price, close_price, volume)
               VALUES (%(ticker)s, %(date)s, %(open)s, %(high)s, %(low)s, %(close)s, %(volume)s)
               ON DUPLICATE KEY UPDATE
                 open_price=VALUES(open_price), high_price=VALUES(high_price),
                 low_price=VALUES(low_price), close_price=VALUES(close_price),
                 volume=VALUES(volume)""",
            rows
        )
        cur.close()


@retry_on_deadlock
def upsert_short_rows(rows):
    """rows: (ticker, trade_date, short_ratio) 튜플 목록. short_ratio = KRX 공매도 잔고 '비중'(%)."""
    if not rows:
        return
    with get_conn() as conn:
        cur = conn.cursor()
        cur.executemany(
            """INSERT INTO short_balance (ticker, trade_date, short_ratio)
               VALUES (%s, %s, %s)
               ON DUPLICATE KEY UPDATE short_ratio=VALUES(short_ratio)""",
            rows
        )
        cur.close()


def max_price_date():
    """price_history에 저장된 가장 최근 trade_date (datetime.date). 비어 있으면 None."""
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT MAX(trade_date) FROM price_history")
        (value,) = cur.fetchone()
        cur.close()
    return value


def max_short_trade_date():
    """short_balance에 저장된 가장 최근 trade_date (datetime.date). 비어 있으면 None."""
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT MAX(trade_date) FROM short_balance")
        (value,) = cur.fetchone()
        cur.close()
    return value


@retry_on_deadlock
def update_issuance_rows(values):
    """values: {ticker: 순발행}. 이번에 못 구한 종목은 이전 값을 지우지 않고 그대로 둔다."""
    if not values:
        return
    with get_conn() as conn:
        cur = conn.cursor()
        cur.executemany("UPDATE stocks SET issuance_252=%s WHERE ticker=%s",
                        [(v, t) for t, v in values.items()])
        cur.close()

@retry_on_deadlock
def update_dart_rows(rows):
    """rows: [(dart_buyback_dt, dart_dilution_dt, dart_checked_dt, ticker)]. 조회에 실패한 종목은 rows에 없어 이전 값을 유지한다."""
    if not rows:
        return
    with get_conn() as conn:
        cur = conn.cursor()
        cur.executemany("UPDATE stocks SET dart_buyback_dt=%s, dart_dilution_dt=%s, dart_checked_dt=%s WHERE ticker=%s", rows)
        cur.close()

def _test_retry_on_deadlock():
    calls = {"n": 0}

    @retry_on_deadlock
    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise mysql.connector.errors.InternalError(errno=DEADLOCK_ERRNO, msg="deadlock")
        return "ok"

    assert flaky() == "ok"
    assert calls["n"] == 3

    @retry_on_deadlock
    def always_fails():
        raise mysql.connector.errors.InternalError(errno=DEADLOCK_ERRNO, msg="deadlock")

    try:
        always_fails()
        assert False, "should have raised after exhausting retries"
    except mysql.connector.errors.InternalError:
        pass

    @retry_on_deadlock
    def non_deadlock_error():
        raise mysql.connector.errors.InternalError(errno=1045, msg="access denied")

    try:
        non_deadlock_error()
        assert False, "non-deadlock errors must not be retried away"
    except mysql.connector.errors.InternalError as e:
        assert e.errno == 1045


if __name__ == "__main__":
    _test_retry_on_deadlock()
    print("db.py self-check passed")
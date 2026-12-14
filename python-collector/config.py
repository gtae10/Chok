import os

import krx_guard  # noqa: F401 - KRX 요청 보호(차단 감지·속도 제한·로그인 제한)를 모든 스크립트에 건다

DB_HOST = os.environ.get("DB_HOST", "localhost")
DB_PORT = int(os.environ.get("DB_PORT", "3306"))
DB_NAME = os.environ.get("DB_NAME", "chok")
DB_USER = os.environ.get("DB_USER", "root")
DB_PASSWORD = os.environ.get("DB_PASSWORD", "")

TOP_N_STOCKS = int(os.environ.get("TOP_N_STOCKS", "100"))
MARKETS = ["KOSPI", "KOSDAQ"]
PRICE_HISTORY_DAYS = 1825  # 5년치 - 여러 시장 국면(상승/하락/횡보)을 포함해 백테스트 신뢰도를 높이기 위함
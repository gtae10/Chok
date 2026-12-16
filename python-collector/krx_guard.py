"""KRX(data.krx.co.kr) 요청 보호 - config.py가 불러오므로 수집기·실험 스크립트 모두에 걸린다.

1) 차단 감지: 응답에 'ip-block'이 보이면 data/krx_blocked_until.txt 에 24시간 뒤 시각을 적고 KrxBlocked를 던진다.
   그 시각까지는 이 PC의 어떤 프로세스도 KRX에 요청을 보내지 않는다 (차단 중 재시도가 차단을 늘리지 않게).
2) 속도 제한: KRX 요청은 동시 2개, 요청 시작 간격 0.3초 이상.
3) 로그인 제한: 한 프로세스에서 로그인 요청은 3번까지 (pykrx는 로그인 실패 시 요청마다 다시 로그인한다).
4) CHOK_KRX_OFFLINE=1 이면 KRX 요청을 아예 보내지 않는다 - 확인·테스트 실행용.
requests.Session.request 를 감싸므로 pykrx·FinanceDataReader 어느 쪽 요청이든 걸린다 (pykrx는 import만 해도 로그인한다).
"""
import datetime
import os
import threading
import time

import requests

BLOCK_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "krx_blocked_until.txt")
BLOCK_HOURS = 24
MAX_CONCURRENT = 2
MIN_INTERVAL = 0.3
MAX_LOGINS = 3
LOGIN_PATH = "MDCCOMS001D1"
# KRX 약관(제10조 제2호)이 자동화 수집을 금지 - 2026-12-15 차단 안내 확인 후 웹 수집 중지 (D36).
# 시세는 공식 KRX Open API(openapi.krx.co.kr)로 옮긴다. 그 주소는 이 보호 대상이 아니다.
WEB_SCRAPING_PAUSED = True


class KrxBlocked(Exception):
    pass


_sem = threading.Semaphore(MAX_CONCURRENT)
_lock = threading.Lock()
_last_start = 0.0
_logins = 0


def blocked_until():
    """차단 표시가 살아 있으면 그 시각, 아니면 None."""
    try:
        with open(BLOCK_FILE, encoding="utf-8") as f:
            until = datetime.datetime.fromisoformat(f.read().strip())
    except (OSError, ValueError):
        return None
    return until if until > datetime.datetime.now() else None


def offline_reason():
    """KRX에 요청하면 안 되는 이유 (없으면 None)."""
    if WEB_SCRAPING_PAUSED:
        return "KRX 웹 수집 중지 (약관상 자동화 수집 금지 - D36, 시세는 Open API - D38)"
    if os.environ.get("CHOK_KRX_OFFLINE") == "1":
        return "CHOK_KRX_OFFLINE=1"
    until = blocked_until()
    return f"KRX IP 차단 표시 ({until:%m-%d %H:%M}까지, {BLOCK_FILE})" if until else None


def mark_blocked():
    os.makedirs(os.path.dirname(BLOCK_FILE), exist_ok=True)
    until = datetime.datetime.now() + datetime.timedelta(hours=BLOCK_HOURS)
    with open(BLOCK_FILE, "w", encoding="utf-8") as f:
        f.write(until.isoformat(timespec="seconds"))


_orig_request = requests.Session.request


def _guarded_request(self, method, url, *args, **kwargs):
    if "data.krx.co.kr" not in str(url):
        return _orig_request(self, method, url, *args, **kwargs)
    global _last_start, _logins
    reason = offline_reason()
    if reason:
        raise KrxBlocked(f"요청 안 보냄: {reason}")
    if LOGIN_PATH in str(url):
        with _lock:
            _logins += 1
            if _logins > MAX_LOGINS:
                raise KrxBlocked(f"로그인 {MAX_LOGINS}번 초과 - 이 실행에서 KRX 중단")
    with _sem:
        with _lock:
            wait = _last_start + MIN_INTERVAL - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            _last_start = time.monotonic()
        resp = _orig_request(self, method, url, *args, **kwargs)
    if "ip-block" in resp.text:
        mark_blocked()
        raise KrxBlocked(f"KRX가 IP를 차단함 - {BLOCK_HOURS}시간 동안 KRX 요청 중단")
    return resp


requests.Session.request = _guarded_request

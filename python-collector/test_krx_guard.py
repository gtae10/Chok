"""krx_guard 자가점검 - 네트워크 없이 가짜 응답으로 확인한다. python test_krx_guard.py"""
import os
import tempfile

import requests

import krx_guard as g

# 중지 상태: KRX 웹 요청은 보내지 않고, Open API 주소는 통과
calls = []
g._orig_request = lambda self, m, url, *a, **k: calls.append(url) or type("R", (), {"text": "{}"})()
assert g.offline_reason() and "D36" in g.offline_reason()
try:
    requests.Session().post("https://data.krx.co.kr/x")
    raise AssertionError("중지 중인데 요청이 나감")
except g.KrxBlocked:
    pass
requests.Session().get("https://data-dbg.krx.co.kr/svc/apis/sto/stk_bydd_trd")
requests.Session().get("https://openapi.krx.co.kr/x")
assert len(calls) == 2
g.WEB_SCRAPING_PAUSED = False  # 아래는 중지가 풀린 뒤의 보호 동작 점검

os.environ.pop("CHOK_KRX_OFFLINE", None)  # 가짜 응답만 쓰므로 실제 요청은 나가지 않는다

calls = []


class Resp:
    def __init__(self, text):
        self.text = text


def fake(self, method, url, *a, **k):
    calls.append(url)
    return Resp(fake.text)


fake.text = "{}"
g._orig_request = fake
g.BLOCK_FILE = os.path.join(tempfile.mkdtemp(), "krx_blocked_until.txt")
s = requests.Session()
KRX = "https://data.krx.co.kr/comm/bldAttendant/getJsonData.cmd"


def raises(fn):
    try:
        fn()
    except g.KrxBlocked:
        return True
    return False


# 정상 응답은 통과
assert s.post(KRX).text == "{}" and len(calls) == 1

# 오프라인 표시면 보내지 않는다
os.environ["CHOK_KRX_OFFLINE"] = "1"
assert raises(lambda: s.post(KRX)) and len(calls) == 1
del os.environ["CHOK_KRX_OFFLINE"]

# 차단 페이지 -> 표시 파일 생성, 이후 요청은 보내지 않는다
fake.text = '<div class="ip-block-page">'
assert raises(lambda: s.post(KRX)) and len(calls) == 2
assert g.blocked_until() is not None
fake.text = "{}"
assert raises(lambda: s.post(KRX)) and len(calls) == 2

# KRX가 아닌 요청(DART·네이버)은 차단 중에도 통과
assert s.get("https://opendart.fss.or.kr/api/x").text == "{}" and len(calls) == 3

# 로그인은 프로세스당 3번까지
os.remove(g.BLOCK_FILE)
login = "https://data.krx.co.kr/contents/MDC/COMS/client/MDCCOMS001D1.cmd"
for _ in range(3):
    s.post(login)
assert raises(lambda: s.post(login)) and len(calls) == 6

print("krx_guard self-check passed")

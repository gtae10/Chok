"""KRX Open API(data-dbg.krx.co.kr) 일별매매정보 - 하루치 전 종목을 시장별 1번에 받는다 (D38).
키는 환경변수 KRX_API_KEY. 서비스(유가증권·코스닥 일별매매정보)마다 이용 승인이 필요하고 하루 10,000회 제한.
수정주가가 아니다 - 액면분할 같은 일이 있으면 그 종목 과거 시세는 따로 맞춰야 한다."""
import datetime
import os

import requests

URL = "https://data-dbg.krx.co.kr/svc/apis/sto/{}"
SERVICES = {"KOSPI": "stk_bydd_trd", "KOSDAQ": "ksq_bydd_trd"}


class OpenApiError(Exception):
    pass


def _int(v):
    try:
        return int(str(v).replace(",", ""))
    except ValueError:
        return 0


def parse(rows, market):
    """API 행 -> {ticker, name, market, market_cap, open, high, low, close, volume}. 종가 없는 행(거래정지 등)은 뺀다."""
    out = []
    for r in rows:
        close = _int(r.get("TDD_CLSPRC"))
        if close <= 0:
            continue
        out.append({
            "ticker": r["ISU_CD"], "name": r.get("ISU_NM", r["ISU_CD"]), "market": market,
            "market_cap": _int(r.get("MKTCAP")),
            # 체결 없는 날은 시가/고가/저가가 0으로 온다 - 종가로 채운다 (fill_missing_ohl과 같은 규칙)
            "open": _int(r.get("TDD_OPNPRC")) or close, "high": _int(r.get("TDD_HGPRC")) or close,
            "low": _int(r.get("TDD_LWPRC")) or close, "close": close, "volume": _int(r.get("ACC_TRDVOL")),
        })
    return out


def fetch_day_raw(day: datetime.date):
    """그날 시장별 API 원본 행 {market: [행]}. 휴장일·아직 발표 전이면 빈 목록. 키가 없거나 거부되면 OpenApiError.
    CHOK_KRX_OFFLINE=1이면 요청하지 않는다(확인·테스트 실행)."""
    if os.environ.get("CHOK_KRX_OFFLINE") == "1":
        raise OpenApiError("CHOK_KRX_OFFLINE=1")
    key = os.environ.get("KRX_API_KEY", "").strip()
    if not key:
        raise OpenApiError("KRX_API_KEY 없음")
    out = {}
    for market, svc in SERVICES.items():
        try:
            r = requests.get(URL.format(svc), params={"basDd": day.strftime("%Y%m%d")},
                             headers={"AUTH_KEY": key}, timeout=30)
        except requests.RequestException as e:  # 예외 문구에 헤더가 섞이지 않게 종류만 남긴다
            raise OpenApiError(f"{market} {day} 요청 실패: {type(e).__name__}") from None
        if r.status_code != 200:
            raise OpenApiError(f"{market} {day} HTTP {r.status_code}: {r.text[:100]}")
        out[market] = r.json().get("OutBlock_1", [])
    return out


def fetch_day(day: datetime.date):
    """그날 두 시장 전 종목 (parse 형식)."""
    return [row for market, rows in fetch_day_raw(day).items() for row in parse(rows, market)]

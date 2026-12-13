// 사실 기반 태그 표시 - 대시보드/종목 상세 공용. 정의는 TagService(서버)와 docs/PROJECT_PLAN.md 4장.
// 태그 색은 사전 가설 방향을 따른다: "나을 것" = 남색, "못할 것" = 옅은 회색. 빨강·파랑(시세 색)은 쓰지 않는다. 매수/매도 신호는 아니다.
// hyp = 사전 가설(검증 전에 정해 둔 방향. python-collector/evaluate_tags.py EXPECTED_SIGN과 같게 유지)
// tip = 마우스를 올렸을 때 뜨는 쉬운 설명, desc = 용어 설명의 정확한 정의, basis = 화면 하단 설명의 근거·검증 상태 (PROJECT_PLAN 5.4 백테스트 기준선)
const TAG_META = {
    MOMENTUM_TOP20: {
        tip: "지난 1년 상승률 상위 20%",
        hyp: "이후 시장 평균보다 나을 것",
        label: "모멘텀 상위 20%",
        desc: "12-1개월 모멘텀이 오늘 분석 종목 중 상위 20%",
        basis: "과거 5년 백테스트에서 50영업일 뒤 시장 평균보다 평균 +3.4% 높았지만, 구간별로 같은 방향이 나온 비율이 65%로 검증 기준(70%)에 못 미쳤습니다."
    },
    LOW_VOL20: {
        tip: "주가 등락 폭이 작은 종목",
        hyp: "이후 시장 평균보다 나을 것",
        label: "저변동성",
        desc: "최근 60영업일 일간 등락 폭(표준편차)이 오늘 분석 종목 중 하위 20%",
        basis: "과거 5년 백테스트에서 시장 평균 대비 초과수익이 거의 0이었습니다. 시장 중앙값을 넘을 확률은 조금 높지만 평균 수익은 비슷합니다."
    },
    ISSUANCE_UP: {
        tip: "1년 새 주식 수 증가 (유상증자 등)",
        hyp: "이후 시장 평균보다 못할 것",
        label: "주식수 증가",
        desc: "1년 전보다 주식수가 2% 넘게 늘었음 (유상증자·합병 등)",
        basis: "주식수를 늘린 종목이 이후 부진하다는 연구가 반복 보고됐고, 과거 5년 순위 분석에서도 10개 구간 모두 같은 방향이었습니다. 다만 2% 경계로 자른 이 태그로는 차이가 뚜렷하지 않았습니다."
    },
    BUYBACK: {
        tip: "1년 새 주식 수 감소 (자사주 소각 등)",
        hyp: "이후 시장 평균보다 나을 것",
        label: "주식수 감소",
        desc: "1년 전보다 주식수가 2% 넘게 줄었음 (자사주 소각 등)",
        basis: "주식수를 줄인 종목이 이후 나은 경향이 연구로 보고됐지만, 과거 5년 백테스트에서는 검증 기준을 통과하지 못했습니다."
    },
    BREAKOUT_52W: {
        tip: "1년 중 최고가 경신",
        hyp: "이후 시장 평균보다 나을 것",
        label: "52주 신고가 돌파",
        desc: "오늘 종가가 직전 1년(252영업일) 최고 종가 이상",
        basis: "과거 5년 백테스트에서 20·50영업일 뒤 시장 평균보다 평균 +4% 안팎 높았지만, 구간별로 같은 방향이 나온 비율이 49~65%로 검증 기준(70%)에 못 미쳤습니다. 매수 신호가 아니라 검증 중인 사실 표시입니다."
    },
    DART_BUYBACK: {
        tip: "최근 20거래일 안에 자사주 취득·소각 공시",
        hyp: "이후 시장 평균보다 나을 것",
        label: "자사주 취득·소각 공시",
        desc: "DART에 자기주식 취득(신탁 포함)·주식 소각 결정 공시가 접수된 다음 거래일부터 20거래일 동안 (정정·자회사 공시 제외)",
        basis: "자사주를 사들인 종목이 이후 나은 경향이 연구로 보고됐습니다. 우리 과거 실험(2021~2026)에서는 취득 공시 뒤 20일 +0.5%로 통계적으로 뚜렷하지 않았고, 소각은 오히려 반대 방향(−0.7%)이었습니다. 당일 공시는 다음 날부터 태그가 붙습니다."
    },
    DART_DILUTION: {
        tip: "최근 20거래일 안에 유상증자·CB·BW·EB 공시",
        hyp: "이후 시장 평균보다 못할 것",
        label: "증자·CB 공시",
        desc: "DART에 유상증자·전환사채(CB)·신주인수권부사채(BW)·교환사채(EB) 발행 결정 공시가 접수된 다음 거래일부터 20거래일 동안 (정정·자회사 공시 제외). EB는 자사주로 교환해 엄밀히는 새 주식 발행이 아닙니다",
        basis: "새 주식을 찍거나 찍을 수 있는 채권을 낸 종목이 이후 부진하다는 연구가 반복 보고됐습니다. 우리 과거 실험에서는 유상증자 공시 뒤 20일 −0.6%로 가설 방향이었지만 통계적으로 뚜렷하지 않았습니다. 당일 공시는 다음 날부터 태그가 붙습니다."
    },
    NEWS_POS: {
        tip: "최근 3일 실적·수주 등 큰 호재 뉴스",
        hyp: "이후 시장 평균보다 나을 것",
        label: "재료성 호재",
        desc: "최근 3일 뉴스 중 실적·수주 등 구체적 재무 영향이 큰 긍정 뉴스가 있음 (감성점수 0.8 이상)",
        basis: "과거 뉴스를 소급 수집할 수 없어 백테스트가 불가능하고, 실전 기록으로만 검증합니다. 0.8은 개별 뉴스 점수 상위 1% 미만에 해당합니다."
    },
    NEWS_NEG: {
        tip: "최근 3일 큰 악재 뉴스",
        hyp: "이후 시장 평균보다 못할 것",
        label: "재료성 악재",
        desc: "최근 3일 뉴스 중 구체적 재무 영향이 큰 부정 뉴스가 있음 (감성점수 -0.8 이하)",
        basis: "재료성 호재와 같은 방식으로, 실전 기록으로만 검증합니다."
    }
};

// 사전 가설 방향 → 태그 색 클래스
function tagTone(key) {
    return TAG_META[key] && TAG_META[key].hyp.indexOf("못할") >= 0 ? " fact-tag--neg" : " fact-tag--pos";
}

// 0~100 점수 색: 55 미만 옅은 회색, 55 이상 본문색. 점수 없음("-")은 색 없음
// (빈 문자열 대신 스타일 없는 클래스 — stock-detail.js 가 classList.add 에 넘기는데 빈 문자열이면 예외)
function scoreTone(v) {
    if (v == null || v === "" || isNaN(Number(v))) return "score-na";
    return Number(v) < 55 ? "score-lo" : "score-hi";
}

// 모멘텀 = 주가 수익률이라 시세 관례: ±1% 안이면 회색, 그보다 크면 빨강(상승), 작으면 파랑(하락)
function momentumTone(v) {
    return v > 1 ? "trend-pos" : v < -1 ? "trend-neg" : "trend-flat";
}

// "2026-11-07" → "11-07 (Fri)", full 이면 "2026-11-07 (Fri)". 요일은 영어만. UTC 로 읽어 시간대에 따라 하루 밀리지 않게
const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
function fmtDay(iso, full) {
    if (!iso) return "";
    const d = new Date(iso + "T00:00:00Z");
    if (isNaN(d)) return iso;
    return (full ? iso : iso.slice(5)) + " (" + WEEKDAYS[d.getUTCDay()] + ")";
}

// 감성 상태(RecommendationResponse.sentimentStatus): 뉴스가 없거나 분석을 못 한 종목은 0(중립) 대신 문구를 보여준다.
// 실제 분석 결과면 null - 호출한 쪽이 점수를 그대로 쓴다
function sentimentStatusTag(item, long) {
    if (item.sentimentStatus === "NO_NEWS") {
        return '<span class="nuance-tag nuance-tag--neutral" title="최근 3일 안에 수집된 뉴스가 없어 감성점수가 없습니다. 종합점수에는 중립(0)으로 들어갑니다.">데이터 없음</span>';
    }
    if (item.sentimentStatus === "FALLBACK") {
        return '<span class="nuance-tag nuance-tag--neutral" title="뉴스를 일시적으로 분석하지 못해 감성점수를 믿기 어렵습니다.">' +
            (long ? "일시적으로 분석하지 못했습니다" : "일시 분석 불가") + '</span>';
    }
    return null;
}

// 공용 숫자 포맷: 1234.5 → "1,235", 수익률 → "+2.7%" / "-2.7%" (대시보드 기존 표기 그대로)
function fmtNum(v) { return Math.round(v).toLocaleString("ko-KR"); }
function fmtSignedPct(v) { return (v > 0 ? "+" : "") + Number(v).toFixed(1) + "%"; }

// iso 날짜가 오늘(KST)보다 평일 3일 넘게 지났으면 지난 달력 일수, 아니면 0 (오래된 데이터 표시용)
function staleDays(iso) {
    const from = Date.parse(iso + "T00:00:00Z");
    if (isNaN(from)) return 0;
    const today = Date.parse(new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10) + "T00:00:00Z");
    let weekdays = 0;
    for (let t = from + 86400000; t <= today; t += 86400000) {
        const w = new Date(t).getUTCDay();
        if (w !== 0 && w !== 6) weekdays++;
    }
    return weekdays > 3 ? Math.round((today - from) / 86400000) : 0;
}

// 코스피 200일선 규칙 2회차 실험 결과 — 시장 줄 말풍선(브리핑·상세)과 실전 성과 후보 카드가 같이 쓴다
const KS_TREND_NOTE = "2회차 실험(2021-01~2024-06 개발 기간 한정): 항상 보유 누적 −5.0%·최대낙폭 −34.8%, 200일선 위일 때만 보유 +7.5%·−12.0%(보유 54%). " +
    "50일 창 평균이 기준선(항상 보유) 대비 +1.15%로 크기 기준(2%) 미달(일관성 8/10은 통과), 검증 미통과 · 확인 기간 미사용.";

// 시장 상태 줄 (GET /api/market/state) — 브리핑 #marketLine, 상세 #rulePlanMarket 공용.
// 실험 규칙 표시일 뿐 검증된 신호가 아니다. 데이터가 오래됐으면 가능/쉬기 판정을 빼고 날짜만 알린다
async function loadMarketLine(el) {
    if (!el) return;
    let text;
    try {
        const res = await fetch("/api/market/state");
        if (!res.ok) throw new Error("HTTP " + res.status);
        const m = await res.json();
        if (!m || m.close == null) text = "시장 데이터 부족(200거래일 미만)";
        else {
            const old = staleDays(m.asOf);
            text = "시장(코스피) " + fmtDay(m.asOf, true) + " 종가 " + fmtNum(m.close) + " · 200일선 " + fmtNum(m.ma200) + " " +
                (m.above ? "위" : "아래") + " (" + fmtSignedPct(m.gapPct) + ")" +
                (old ? " (데이터 " + old + "일 전 · 판정 생략)" : " → 200일선 규칙(실험)상 신규 매수 " + (m.above ? "가능" : "쉬기")) +
                " · 검증된 신호 아님";
            el.dataset.tip = KS_TREND_NOTE;   // 마우스·키보드 포커스·탭에서 말풍선
        }
    } catch (e) {
        console.error(e);
        text = "시장 상태를 불러오지 못했습니다";
    }
    el.textContent = text;
    el.hidden = false;
}

// 태그에 마우스를 올리면 뜨는 쉬운 한 줄 설명 (tip). 자세한 정의(desc)는 용어 설명에 둔다
function tagTip(key) {
    const m = TAG_META[key];
    return m ? ' data-tip="' + m.tip + '"' : "";
}

function renderTags(tags) {
    if (!tags || tags.length === 0) return "-";
    return tags.filter(function(t) { return TAG_META[t]; }).map(function(t) {
        const m = TAG_META[t];
        return '<span class="fact-tag' + tagTone(t) + '"' + tagTip(t) + '>' + m.label + '</span>';
    }).join("");
}

// 화면 하단 "지표·태그 설명" - #tagGlossary가 있는 페이지에만 채운다
function renderGlossary() {
    const el = document.getElementById("tagGlossary");
    if (!el) return;
    const item = function(term, desc, basis) {
        return '<dt>' + term + '</dt><dd>' + desc + (basis ? '<span class="glossary__basis">' + basis + '</span>' : '') + '</dd>';
    };
    el.innerHTML =
        '<h2>지표·태그 설명</h2>' +
        '<dl class="glossary">' +
            item("12-1 모멘텀",
                "약 1년 전(252영업일 전)부터 1개월 전(21영업일 전)까지의 주가 수익률입니다. 최근 1개월은 단기 되돌림 효과를 피하려고 뺍니다. 점수 계산에는 넣지 않는 참고 지표입니다.",
                "생존편향을 없앤 과거 5년 검증에서 모멘텀이 높은 종목이 이후에도 나은 경향이 있었지만 구간별로 흔들렸습니다(가장 최근 구간은 반대 방향).") +
            Object.keys(TAG_META).map(function(k) {
                const m = TAG_META[k];
                return item('<span class="fact-tag' + tagTone(k) + '">' + m.label + '</span>', m.desc, m.basis);
            }).join("") +
        '</dl>' +
        '<p class="prob-caveat">태그는 지금 상태를 나타내는 사실이지 매수·매도 신호가 아닙니다. 분석할 때마다 그날 태그를 기록해 두고, ' +
        '태그별로 이후 5·20·50영업일 동안 시장 평균보다 나았는지를 미리 정한 기준으로 검증합니다(5영업일 기준 첫 판정은 2026년 11월 중순 예상). ' +
        '"순위"형 태그(상위·하위 20%)는 그날 분석한 종목끼리 비교한 것입니다.</p>';
}

renderGlossary();

// 태그 설명 말풍선: 화면 기준(fixed)으로 띄워 표·가로 스크롤 안에서도 잘리지 않는다.
// 마우스 말고 키보드 포커스(tabindex)·터치(탭하면 포커스)로도 뜬다
(function () {
    const tip = document.createElement("div");
    tip.className = "tip";
    tip.id = "chokTip";
    tip.hidden = true;
    tip.setAttribute("role", "tooltip");
    document.addEventListener("DOMContentLoaded", function () { document.body.appendChild(tip); });

    function show(e) {
        const el = e.target.closest && e.target.closest("[data-tip]");
        if (!el) { tip.hidden = true; return; }
        el.setAttribute("aria-describedby", "chokTip");
        // 모달 <dialog> 는 top layer 라 body 에 붙은 말풍선이 그 뒤로 가려진다 → 열린 창 안이면 그 창에 붙인다
        const host = el.closest("dialog[open]") || document.body;
        if (tip.parentNode !== host) host.appendChild(tip);
        tip.textContent = el.dataset.tip;
        tip.hidden = false;
        const r = el.getBoundingClientRect(), t = tip.getBoundingClientRect();
        let top = r.top - t.height - 8;
        if (top < 8) top = r.bottom + 8;   // 위에 자리가 없으면 아래로
        tip.style.top = top + "px";
        tip.style.left = Math.max(8, Math.min(window.innerWidth - t.width - 8, r.left + r.width / 2 - t.width / 2)) + "px";
    }
    document.addEventListener("mouseover", show);
    document.addEventListener("focusin", show);
    document.addEventListener("focusout", function () { tip.hidden = true; });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") tip.hidden = true; });
    document.addEventListener("scroll", function () { tip.hidden = true; }, true);
})();

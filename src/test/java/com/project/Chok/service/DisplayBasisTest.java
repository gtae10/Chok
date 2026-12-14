package com.project.Chok.service;

import com.project.Chok.domain.Recommendation;
import org.junit.jupiter.api.Test;

import java.time.LocalDate;

import static com.project.Chok.service.RecommendationService.priceBasisLabel;
import static org.assertj.core.api.Assertions.assertThat;

/** 감성 상태 3가지 구분과 가격 기준일 문구 (평일·주말·휴장·밀림). */
class DisplayBasisTest {

    private static LocalDate d(String s) { return LocalDate.parse(s); }

    @Test
    void price_basis_on_a_trading_day_after_close() {
        // 2026-12-11(Fri) 장 마감 뒤 수집 → 오늘 종가
        assertThat(priceBasisLabel(d("2026-12-11"), d("2026-12-11"))).isEqualTo("가격 기준일: 2026-12-11");
    }

    @Test
    void price_basis_on_a_trading_day_before_todays_close_is_collected() {
        // 2026-12-14(Mon) 낮, 최신 종가는 금요일
        assertThat(priceBasisLabel(d("2026-12-11"), d("2026-12-14"))).isEqualTo("직전 거래일(2026-12-11) 종가 기준");
    }

    @Test
    void price_basis_on_weekend() {
        assertThat(priceBasisLabel(d("2026-12-11"), d("2026-12-13"))).isEqualTo("직전 거래일(2026-12-11) 종가 기준");
    }

    @Test
    void price_basis_across_krx_holidays() {
        // 12-25(Fri) 성탄절 휴장 → 12-28(Mon)의 직전 거래일은 12-24
        assertThat(priceBasisLabel(d("2026-12-24"), d("2026-12-25"))).isEqualTo("직전 거래일(2026-12-24) 종가 기준");
        assertThat(priceBasisLabel(d("2026-12-24"), d("2026-12-28"))).isEqualTo("직전 거래일(2026-12-24) 종가 기준");
        // 12-31 연말휴장 + 1-1 신정 → 2027-01-04(Mon)의 직전 거래일은 12-30
        assertThat(priceBasisLabel(d("2026-12-30"), d("2027-01-04"))).isEqualTo("직전 거래일(2026-12-30) 종가 기준");
    }

    @Test
    void stale_price_is_not_called_previous_trading_day() {
        assertThat(priceBasisLabel(d("2026-12-10"), d("2026-12-14"))).isEqualTo("가격 기준일: 2026-12-10 (최근 거래일 종가 아님)");
        assertThat(priceBasisLabel(null, d("2026-12-14"))).isNull();
    }

    @Test
    void missed_trading_days_skip_weekends_and_krx_holidays() {
        assertThat(RecommendationService.tradingDaysAfter(d("2026-12-11"), d("2026-12-14"))).isEqualTo(1);   // 금 → 월
        assertThat(RecommendationService.tradingDaysAfter(d("2026-12-11"), d("2026-12-11"))).isZero();
        // 12-24 → 2027-01-04: 25일·31일·1일 휴장, 주말 제외 = 12-28, 29, 30, 1-4
        assertThat(RecommendationService.tradingDaysAfter(d("2026-12-24"), d("2027-01-04"))).isEqualTo(4);
    }

    @Test
    void news_window_counts_trading_days() {
        // 목요일: 거래일 3개 전 = 월요일 (달력 3일과 같음)
        assertThat(RecommendationService.tradingDaysBefore(d("2026-12-10"), 3)).isEqualTo(d("2026-12-07"));
        // 월요일: 금·목·수 → 수요일 (달력 3일이면 금요일까지만 봤다)
        assertThat(RecommendationService.tradingDaysBefore(d("2026-12-14"), 3)).isEqualTo(d("2026-12-09"));
        // 2027-01-04(Mon): 12-31·1-1 휴장을 건너뛰어 12-30, 12-29, 12-28
        assertThat(RecommendationService.tradingDaysBefore(d("2027-01-04"), 3)).isEqualTo(d("2026-12-28"));
    }

    @Test
    void sentiment_status_three_ways() {
        assertThat(rec("OK", 0.4, "2026-12-11").sentimentStatus()).isEqualTo("ANALYZED");
        assertThat(rec("OK", 0.0, "2026-12-11").sentimentStatus()).isEqualTo("ANALYZED");   // 분석했더니 0점
        assertThat(rec("OK", null, "2026-12-11").sentimentStatus()).isEqualTo("NO_NEWS");
        assertThat(rec("FALLBACK", null, "2026-12-11").sentimentStatus()).isEqualTo("FALLBACK");
        assertThat(rec("FALLBACK", 0.4, "2026-12-11").sentimentStatus()).isEqualTo("FALLBACK");
        // material_news_score 저장 전(2026-09-30 이전) 행은 뉴스 0건인지 알 수 없다 - 분석값으로 둔다
        assertThat(rec("OK", null, "2026-09-29").sentimentStatus()).isEqualTo("ANALYZED");
    }

    private static Recommendation rec(String quality, Double material, String date) {
        Recommendation r = new Recommendation();
        r.setSentimentDataQuality(quality);
        r.setMaterialNewsScore(material);
        r.setRecDate(d(date));
        return r;
    }
}

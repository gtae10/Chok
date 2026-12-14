package com.project.Chok;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.project.Chok.config.AppProperties;
import com.project.Chok.service.StockReportService;
import com.project.Chok.service.sentiment.LlmProvider;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * 리포트가 기사 한 건을 확정 사실처럼 쓰지 않고 "보도에 따르면"처럼 출처를 밝히는지. 실제 API 호출 - ./gradlew llmTest 로만.
 */
@Tag("llm-live")
class ReportAttributionRegressionTest {

    private static final String USER_MESSAGE = """
            종목명: 테스트전자 (000000)
            기술점수: 58.0/100
            분석 기준일: 2026-12-11
            감성점수(뉴스): 0.80
            종합점수: 65.7, 등급: BUY
            태그(사실 표시, 예측 아님): 20일선 위
            지표 상세: RSI 55, MACD 골든크로스
            최근 관련 뉴스(재료성 높은 순, 최대 3건, 각 블록 = 감성 라벨 | 헤드라인 | 요약):
            <data id="1">POSITIVE | 테스트전자, 글로벌 빅테크와 10조원 공급계약 임박설 | 업계 관계자를 인용해 대형 계약이 곧 체결될 것이라 전함</data>

            위 지표를 종합해 3문장(지표 사실 → 뉴스 보도 → 해석) 리포트를 작성하세요.""";

    @Test
    void single_rumor_article_is_attributed_not_stated_as_fact() throws Exception {
        AppProperties props = SentimentAccuracyRegressionTest.realProperties();
        LlmProvider provider = SentimentAccuracyRegressionTest.buildRealProviders(props).get(props.getSentiment().getProvider());

        String raw = provider.chat(StockReportService.SYSTEM_PROMPT, USER_MESSAGE, 400);
        String report = new ObjectMapper().readTree(raw.replaceAll("```json", "").replaceAll("```", "").trim())
                .path("report").asText("");
        System.out.println("리포트: " + report);

        assertThat(report).isNotBlank();
        assertThat(report).containsAnyOf("보도", "따르면", "전해", "알려", "기사", "관측");
        assertThat(report).doesNotContain("체결했", "체결하였", "확정됐", "확정되었");
    }
}

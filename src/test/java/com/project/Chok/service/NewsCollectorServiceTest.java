package com.project.Chok.service;

import com.project.Chok.dto.NewsArticle;
import org.junit.jupiter.api.Test;

import java.time.LocalDateTime;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class NewsCollectorServiceTest {

    @Test
    void parsePublishedAtReadsMinuteAndRejectsShortOrBadValues() {
        assertEquals(LocalDateTime.of(2026, 12, 14, 18, 32), NewsCollectorService.parsePublishedAt("202612141832"));
        assertNull(NewsCollectorService.parsePublishedAt("20261214"));     // 날짜만 - 시각 모름
        assertNull(NewsCollectorService.parsePublishedAt("2026121418xx"));
        assertNull(NewsCollectorService.parsePublishedAt(null));
    }

    @Test
    void fetchRecentNewsReturnsArticlesFromLiveApi() {
        NewsCollectorService service = new NewsCollectorService();
        List<NewsArticle> articles = service.fetchRecentNews("005930", 5);

        assertFalse(articles.isEmpty(), "삼성전자 뉴스가 하나도 조회되지 않음 (API 응답 형식 변경 가능성)");
        assertTrue(articles.size() <= 5);
        articles.forEach(a -> {
            assertFalse(a.getHeadline().isEmpty());
            assertFalse(a.getUrl().isEmpty());
            assertTrue(a.getPublishedAt() != null, "발행 시각을 읽지 못함 (datetime 형식 변경 가능성)");
        });
    }
}

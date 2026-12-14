package com.project.Chok.dto;

import java.time.LocalDate;
import java.time.LocalDateTime;

public class NewsArticle {

    private String headline;
    private String url;
    private LocalDate date;
    private String body; // 본문 앞부분(API 제공, 없을 수 있음) - 종목 관련성 판정에만 쓰고 저장하지 않는다
    private LocalDateTime publishedAt; // 발행 시각(KST, 분 단위). 응답에 없으면 null

    public NewsArticle(String headline, String url, LocalDate date) {
        this(headline, url, date, null);
    }

    public NewsArticle(String headline, String url, LocalDate date, String body) {
        this(headline, url, date, body, null);
    }

    public NewsArticle(String headline, String url, LocalDate date, String body, LocalDateTime publishedAt) {
        this.headline = headline;
        this.url = url;
        this.date = date;
        this.body = body;
        this.publishedAt = publishedAt;
    }

    public LocalDateTime getPublishedAt() { return publishedAt; }

    public String getBody() { return body; }

    public String getHeadline() { return headline; }
    public String getUrl() { return url; }
    public LocalDate getDate() { return date; }
}
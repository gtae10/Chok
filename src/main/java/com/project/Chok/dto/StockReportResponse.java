package com.project.Chok.dto;

public class StockReportResponse {

    private final String reportText;
    private final boolean cached;
    private final String generatedAt;
    private final String basedOnDate;  // 리포트를 만든 분석일 (캐시 재사용이면 그때 분석일)
    private final String latestDate;   // 지금 최신 분석일

    public StockReportResponse(String reportText, boolean cached, String generatedAt,
                               String basedOnDate, String latestDate) {
        this.reportText = reportText;
        this.cached = cached;
        this.generatedAt = generatedAt;
        this.basedOnDate = basedOnDate;
        this.latestDate = latestDate;
    }

    public String getReportText() { return reportText; }
    public boolean isCached() { return cached; }
    public String getGeneratedAt() { return generatedAt; }
    public String getBasedOnDate() { return basedOnDate; }
    public String getLatestDate() { return latestDate; }
}

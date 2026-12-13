package com.project.Chok.domain;

import jakarta.persistence.*;
import java.time.LocalDate;
import java.time.LocalDateTime;

@Entity
@Table(name = "recommendations")
public class Recommendation {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 10)
    private String ticker;

    @Column(name = "rec_date", nullable = false)
    private LocalDate recDate;

    @Column(nullable = false, length = 100)
    private String name;

    @Column(nullable = false, length = 10)
    private String market;

    @Column(name = "technical_score")
    private Double technicalScore;

    @Column(name = "sentiment_score")
    private Double sentimentScore;

    // "OK" | "FALLBACK". FALLBACK이면 이 종목의 뉴스 중 하나 이상이 LLM 호출 실패로 중립(0.0)
    // 대체값을 썼다는 뜻 - sentimentScore/finalScore가 실제 감성 판단을 반영하지 않을 수 있다.
    // (2026-06-27~07-23 API 장애로 638건이 이렇게 오염된 채 저장됐던 사고 이후 추가)
    @Column(name = "sentiment_data_quality", length = 20)
    private String sentimentDataQuality;

    @Column(name = "final_score")
    private Double finalScore;

    // 분석에 쓴 가격의 마지막 거래일 (price_history는 확정 종가만 저장) - 화면 "가격 기준일".
    // 2026-12-13 이전 행은 null
    @Column(name = "price_date")
    private LocalDate priceDate;

    @Column(name = "rise_probability")
    private Double riseProbability;

    @Column(name = "probability_source", length = 10)
    private String probabilitySource;

    @Column(name = "probability_horizon_days")
    private Integer probabilityHorizonDays;

    @Column(name = "notable_horizon_days")
    private Integer notableHorizonDays;

    @Column(name = "notable_horizon_probability")
    private Double notableHorizonProbability;

    @Column(name = "notable_horizon_approx_date")
    private LocalDate notableHorizonApproxDate;

    // "유력 하락구간" - notable_horizon_*의 대칭 버전 (RiseProbabilityService.findNotableFallHorizon)
    @Column(name = "notable_fall_horizon_days")
    private Integer notableFallHorizonDays;

    @Column(name = "notable_fall_horizon_probability")
    private Double notableFallHorizonProbability;

    @Column(name = "notable_fall_horizon_approx_date")
    private LocalDate notableFallHorizonApproxDate;

    // 12-1개월 모멘텀(%) - 화면 참고 지표 전용, 점수·확률 계산에는 안 쓰임. 이력 1년 미만이면 null
    @Column(name = "momentum_12m")
    private Double momentum12m;

    // 52주 신고가 대비 위치(%) - 태그 BREAKOUT_52W 입력, 0 이상 = 신고가 돌파
    @Column(name = "high_52w_gap")
    private Double high52wGap;

    // 태그 입력값 (TagService) - 그날 값 그대로 남겨 나중에 태그를 다시 검증할 수 있게 한다
    @Column(name = "vol60")
    private Double vol60; // 60영업일 일간수익률 표준편차(%)

    @Column(name = "issuance_252")
    private Double issuance252; // 분석 시점의 Stock.issuance252

    // 분석 시점의 Stock.dart_* (태그 DART_BUYBACK/DART_DILUTION)
    @Column(name = "dart_buyback_dt")
    private LocalDate dartBuybackDt;
    @Column(name = "dart_dilution_dt")
    private LocalDate dartDilutionDt;
    @Column(name = "dart_checked_dt")
    private LocalDate dartCheckedDt;

    @Column(name = "material_news_score")
    private Double materialNewsScore; // 최근 lookback 뉴스 중 |감성점수|가 가장 큰 값(부호 포함)

    @Column(length = 20)
    private String recommendation;

    // HOLD 구간 내에서 50점 대비 어느 쪽에 가까운지 세분화한 부가 정보.
    // SLIGHTLY_POSITIVE / SLIGHTLY_NEGATIVE / UNCERTAIN 중 하나, HOLD가 아니면 null.
    @Column(name = "recommendation_nuance", length = 20)
    private String recommendationNuance;

    @Column(columnDefinition = "TEXT")
    private String reason;

    @Column(name = "created_at")
    private LocalDateTime createdAt;

    // material_news_score를 저장하기 시작한 날 - 그 전 행은 뉴스 0건이었는지 알 수 없다
    static final LocalDate MATERIAL_NEWS_SINCE = LocalDate.of(2026, 9, 30);

    /**
     * 감성 상태: ANALYZED(실제 점수) / NO_NEWS(lookback 안에 점수 매긴 뉴스 0건 - 감성 0은 측정값이 아니라
     * 채운 값) / FALLBACK(LLM 호출 실패로 중립 대체값 사용). NO_NEWS는 material_news_score가 null인
     * 것으로 판단한다 - 그 값이 같은 lookback 뉴스의 최대 |점수|라 null이면 뉴스가 하나도 없었다는 뜻.
     */
    public String sentimentStatus() {
        if ("FALLBACK".equals(sentimentDataQuality)) return "FALLBACK";
        if (materialNewsScore == null && recDate != null && !recDate.isBefore(MATERIAL_NEWS_SINCE)) return "NO_NEWS";
        return "ANALYZED";
    }

    public Long getId() { return id; }
    public void setId(Long id) { this.id = id; }

    public String getTicker() { return ticker; }
    public void setTicker(String ticker) { this.ticker = ticker; }

    public LocalDate getRecDate() { return recDate; }
    public void setRecDate(LocalDate recDate) { this.recDate = recDate; }

    public String getName() { return name; }
    public void setName(String name) { this.name = name; }

    public String getMarket() { return market; }
    public void setMarket(String market) { this.market = market; }

    public Double getTechnicalScore() { return technicalScore; }
    public void setTechnicalScore(Double technicalScore) { this.technicalScore = technicalScore; }

    public Double getSentimentScore() { return sentimentScore; }
    public void setSentimentScore(Double sentimentScore) { this.sentimentScore = sentimentScore; }

    public String getSentimentDataQuality() { return sentimentDataQuality; }
    public void setSentimentDataQuality(String sentimentDataQuality) { this.sentimentDataQuality = sentimentDataQuality; }

    public Double getFinalScore() { return finalScore; }
    public void setFinalScore(Double finalScore) { this.finalScore = finalScore; }

    public LocalDate getPriceDate() { return priceDate; }
    public void setPriceDate(LocalDate priceDate) { this.priceDate = priceDate; }

    public Double getRiseProbability() { return riseProbability; }
    public void setRiseProbability(Double riseProbability) { this.riseProbability = riseProbability; }

    public String getProbabilitySource() { return probabilitySource; }
    public void setProbabilitySource(String probabilitySource) { this.probabilitySource = probabilitySource; }

    public Integer getProbabilityHorizonDays() { return probabilityHorizonDays; }
    public void setProbabilityHorizonDays(Integer probabilityHorizonDays) { this.probabilityHorizonDays = probabilityHorizonDays; }

    public Integer getNotableHorizonDays() { return notableHorizonDays; }
    public void setNotableHorizonDays(Integer notableHorizonDays) { this.notableHorizonDays = notableHorizonDays; }

    public Double getNotableHorizonProbability() { return notableHorizonProbability; }
    public void setNotableHorizonProbability(Double notableHorizonProbability) { this.notableHorizonProbability = notableHorizonProbability; }

    public LocalDate getNotableHorizonApproxDate() { return notableHorizonApproxDate; }
    public void setNotableHorizonApproxDate(LocalDate notableHorizonApproxDate) { this.notableHorizonApproxDate = notableHorizonApproxDate; }

    public Integer getNotableFallHorizonDays() { return notableFallHorizonDays; }
    public void setNotableFallHorizonDays(Integer notableFallHorizonDays) { this.notableFallHorizonDays = notableFallHorizonDays; }

    public Double getNotableFallHorizonProbability() { return notableFallHorizonProbability; }
    public void setNotableFallHorizonProbability(Double notableFallHorizonProbability) { this.notableFallHorizonProbability = notableFallHorizonProbability; }

    public LocalDate getNotableFallHorizonApproxDate() { return notableFallHorizonApproxDate; }
    public void setNotableFallHorizonApproxDate(LocalDate notableFallHorizonApproxDate) { this.notableFallHorizonApproxDate = notableFallHorizonApproxDate; }

    public Double getHigh52wGap() { return high52wGap; }
    public void setHigh52wGap(Double high52wGap) { this.high52wGap = high52wGap; }
    public Double getMomentum12m() { return momentum12m; }
    public void setMomentum12m(Double momentum12m) { this.momentum12m = momentum12m; }
    public Double getVol60() { return vol60; }
    public void setVol60(Double vol60) { this.vol60 = vol60; }
    public Double getIssuance252() { return issuance252; }
    public void setIssuance252(Double issuance252) { this.issuance252 = issuance252; }

    public LocalDate getDartBuybackDt() { return dartBuybackDt; }
    public void setDartBuybackDt(LocalDate dartBuybackDt) { this.dartBuybackDt = dartBuybackDt; }
    public LocalDate getDartDilutionDt() { return dartDilutionDt; }
    public void setDartDilutionDt(LocalDate dartDilutionDt) { this.dartDilutionDt = dartDilutionDt; }
    public LocalDate getDartCheckedDt() { return dartCheckedDt; }
    public void setDartCheckedDt(LocalDate dartCheckedDt) { this.dartCheckedDt = dartCheckedDt; }
    public Double getMaterialNewsScore() { return materialNewsScore; }
    public void setMaterialNewsScore(Double materialNewsScore) { this.materialNewsScore = materialNewsScore; }

    public String getRecommendation() { return recommendation; }
    public void setRecommendation(String recommendation) { this.recommendation = recommendation; }

    public String getRecommendationNuance() { return recommendationNuance; }
    public void setRecommendationNuance(String recommendationNuance) { this.recommendationNuance = recommendationNuance; }

    public String getReason() { return reason; }
    public void setReason(String reason) { this.reason = reason; }

    public LocalDateTime getCreatedAt() { return createdAt; }
    public void setCreatedAt(LocalDateTime createdAt) { this.createdAt = createdAt; }
}
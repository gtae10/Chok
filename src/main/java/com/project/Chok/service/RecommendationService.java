package com.project.Chok.service;

import com.project.Chok.config.AppProperties;
import com.project.Chok.domain.*;
import com.project.Chok.dto.NewsArticle;
import com.project.Chok.dto.SentimentResult;
import com.project.Chok.dto.TechnicalIndicatorResult;
import com.project.Chok.repository.*;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Set;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

@Service
public class RecommendationService {

    private static final Logger log = LoggerFactory.getLogger(RecommendationService.class);

    private final StockRepository stockRepository;
    private final PriceHistoryRepository priceHistoryRepository;
    private final TechnicalScoreRepository technicalScoreRepository;
    private final NewsSentimentRepository newsSentimentRepository;
    private final RecommendationRepository recommendationRepository;

    private final TechnicalAnalysisService technicalAnalysisService;
    private final NewsCollectorService newsCollectorService;
    private final SentimentAnalysisService sentimentAnalysisService;
    private final NewsDeduplicationService newsDeduplicationService;
    private final PerformanceTrackingService performanceTrackingService;
    private final TagService tagService;

    private final AppProperties appProperties;

    public RecommendationService(StockRepository stockRepository,
                                 PriceHistoryRepository priceHistoryRepository,
                                 TechnicalScoreRepository technicalScoreRepository,
                                 NewsSentimentRepository newsSentimentRepository,
                                 RecommendationRepository recommendationRepository,
                                 TechnicalAnalysisService technicalAnalysisService,
                                 NewsCollectorService newsCollectorService,
                                 SentimentAnalysisService sentimentAnalysisService,
                                 NewsDeduplicationService newsDeduplicationService,
                                 PerformanceTrackingService performanceTrackingService,
                                 TagService tagService,
                                 AppProperties appProperties) {
        this.stockRepository = stockRepository;
        this.priceHistoryRepository = priceHistoryRepository;
        this.technicalScoreRepository = technicalScoreRepository;
        this.newsSentimentRepository = newsSentimentRepository;
        this.recommendationRepository = recommendationRepository;
        this.technicalAnalysisService = technicalAnalysisService;
        this.newsCollectorService = newsCollectorService;
        this.sentimentAnalysisService = sentimentAnalysisService;
        this.newsDeduplicationService = newsDeduplicationService;
        this.performanceTrackingService = performanceTrackingService;
        this.tagService = tagService;
        this.appProperties = appProperties;
    }

    /**
     * 종목별 분석을 병렬로 실행한다. 뉴스 감성분석이 종목당 블로킹 API 호출 1번(뉴스 여러 건을
     * 배치로 묶어서 요청)을 포함하므로, 순차 실행 시 종목 수만큼 직렬로 대기해야 했음.
     * 스레드풀로 동시에 여러 종목을 처리해 전체 소요 시간을 줄인다.
     * (동시성 상한은 chok.analysis.parallelism 로 조절 — LLM API로 나가는 동시 요청 수 자체는
     * chok.sentiment.max-concurrent-calls로 별도 제한됨)
     */
    // 최신 가격 이후 이만큼 거래일이 지나면 "며칠 전 가격으로 분석 중"이라는 경고를 띄운다.
    // (주말/휴장일은 세지 않음 - 추석 연휴 같은 긴 휴장에 오경고가 뜨던 문제 방지)
    private static final int STALE_PRICE_WARNING_DAYS = 2;

    // 주말 외 KRX 휴장일. 2025~2026-09는 price_history에서 실제로 비어 있는 평일로 검증함.
    // ponytail: 수동 목록 - 매년 말 KRX 휴장일 공지 보고 다음 해 추가 (빠져도 오경고만 뜸)
    private static final Set<LocalDate> KRX_HOLIDAYS = Set.of(
            LocalDate.of(2026, 1, 1), LocalDate.of(2026, 2, 16), LocalDate.of(2026, 2, 17),
            LocalDate.of(2026, 2, 18), LocalDate.of(2026, 3, 2), LocalDate.of(2026, 5, 1),
            LocalDate.of(2026, 5, 5), LocalDate.of(2026, 5, 25), LocalDate.of(2026, 6, 3),
            LocalDate.of(2026, 7, 17), LocalDate.of(2026, 8, 17), LocalDate.of(2026, 9, 24),
            LocalDate.of(2026, 9, 25), LocalDate.of(2026, 10, 5), LocalDate.of(2026, 10, 9),
            LocalDate.of(2026, 12, 25), LocalDate.of(2026, 12, 31),
            // 2027: 법정공휴일+대체공휴일(python holidays 0.105 KR 기준) + KRX 연말휴장. 임시공휴일은 지정 시 추가
            LocalDate.of(2027, 1, 1), LocalDate.of(2027, 2, 8), LocalDate.of(2027, 2, 9),
            LocalDate.of(2027, 3, 1), LocalDate.of(2027, 5, 3), LocalDate.of(2027, 5, 5),
            LocalDate.of(2027, 5, 13), LocalDate.of(2027, 7, 19),
            LocalDate.of(2027, 8, 16), LocalDate.of(2027, 9, 14), LocalDate.of(2027, 9, 15),
            LocalDate.of(2027, 9, 16), LocalDate.of(2027, 10, 4), LocalDate.of(2027, 10, 11),
            LocalDate.of(2027, 12, 27), LocalDate.of(2027, 12, 31)
    );

    /** 전체 분석 결과 - 실패를 성공으로 끝내지 않게 판정한다 (스케줄러·수동 실행·시작 보정 공통). */
    public record AnalysisResult(int processed, int total, boolean snapshotOk,
                                 int newsFailed, int sentimentAnalyzed, int sentimentFallback) {
        static final double MIN_SUCCESS_RATE = 0.9;
        static final double MAX_NEWS_FAILED_RATE = 0.1;

        public boolean succeeded() {
            boolean sentimentBroken = sentimentAnalyzed >= MIN_SAMPLES_FOR_RATE_CHECK
                    && (double) sentimentFallback / sentimentAnalyzed >= ABNORMAL_FALLBACK_RATE;
            return snapshotOk && processed > 0 && processed >= total * MIN_SUCCESS_RATE
                    && newsFailed <= total * MAX_NEWS_FAILED_RATE && !sentimentBroken;
        }

        public String summary() {
            return String.format("종목 %d/%d 성공, 뉴스 실패 %d, 감성 폴백 %d/%d, 태그 스냅샷 %s",
                    processed, total, newsFailed, sentimentFallback, sentimentAnalyzed, snapshotOk ? "성공" : "실패");
        }
    }

    public AnalysisResult runFullAnalysisDetailed(AnalysisStatus status) {
        List<Stock> stocks = stockRepository.findCurrentUniverseOrderByMarketCapDesc();
        LocalDate today = LocalDate.now();
        checkStalePriceData(today, status);
        int total = stocks.size();
        AtomicInteger processed = new AtomicInteger(0);
        AtomicInteger completed = new AtomicInteger(0);

        int poolSize = Math.max(1, appProperties.getAnalysis().getParallelism());
        log.info("전체 분석 시작: {}개 종목, 병렬도={}", total, poolSize);
        if (status != null) status.updateProgress(0, total);

        AtomicInteger sentimentAnalyzed = new AtomicInteger(0);
        AtomicInteger sentimentFallback = new AtomicInteger(0);
        AtomicInteger newsFailed = new AtomicInteger(0);

        ExecutorService executor = Executors.newFixedThreadPool(poolSize);
        try {
            List<CompletableFuture<Void>> futures = stocks.stream()
                    .map(stock -> CompletableFuture.runAsync(() -> {
                        try {
                            analyzeStock(stock, today, sentimentAnalyzed, sentimentFallback, newsFailed);
                            processed.incrementAndGet();
                        } catch (Exception e) {
                            log.error("종목 분석 실패 (ticker={}): {}", stock.getTicker(), e.getMessage());
                        } finally {
                            int done = completed.incrementAndGet();
                            if (status != null) status.updateProgress(done, total);
                        }
                    }, executor))
                    .toList();

            CompletableFuture.allOf(futures.toArray(new CompletableFuture[0])).join();
        } finally {
            executor.shutdown();
            try {
                if (!executor.awaitTermination(5, TimeUnit.SECONDS)) {
                    executor.shutdownNow();
                }
            } catch (InterruptedException e) {
                executor.shutdownNow();
                Thread.currentThread().interrupt();
            }
        }

        log.info("전체 분석 완료: {}/{} 종목", processed.get(), total);
        if (processed.get() < total) log.warn("분석 실패 종목 {}개", total - processed.get());
        warnIfSentimentFailureRateAbnormal(sentimentAnalyzed.get(), sentimentFallback.get());

        // 실전 성과 신규 편입은 중단(2026-09-29 결정) - 기존 보유 종목만 추적한다.
        // 다시 편입하려면 여기서 performanceTrackingService.saveSnapshot(today)를 호출하면 된다.
        // 대신 태그별 기록을 남긴다(C1) - 성과 집계는 python-collector/evaluate_tags.py
        boolean snapshotOk = true;
        try {
            // 같은 날 앞선 분석 뒤 상위 N에서 빠진 종목의 오늘 행은 지운다 - 남기면 화면 목록과
            // 태그 순위 경계(상위 20%)가 이번에 분석하지 않은 종목까지 섞인 채로 계산된다
            List<String> analyzed = stocks.stream().map(Stock::getTicker).toList();
            if (!analyzed.isEmpty()) {
                int removed = recommendationRepository.deleteByRecDateAndTickerNotIn(today, analyzed);
                if (removed > 0) log.info("유니버스에서 빠진 종목의 오늘 추천 {}건 삭제", removed);
            }
            tagService.snapshot(today);
        } catch (Exception e) {
            log.error("태그 스냅샷 저장 실패 (date={}): {}", today, e.getMessage());
            snapshotOk = false;
        }

        return new AnalysisResult(processed.get(), total, snapshotOk,
                newsFailed.get(), sentimentAnalyzed.get(), sentimentFallback.get());
    }

    /** 오래된 가격 데이터로 분석 중이면 AnalysisStatus에 경고를 남긴다 (분석 자체는 막지 않음). */
    private void checkStalePriceData(LocalDate today, AnalysisStatus status) {
        String warning = buildStaleWarning(today);
        if (warning == null) return;
        log.warn(warning);
        if (status != null) status.setPriceDataWarning(warning);
    }

    /**
     * 분석을 실행하지 않고도 현재 가격 데이터가 얼마나 밀려있는지 확인한다.
     * 앱을 켰을 때 대시보드가 분석 실행 여부와 무관하게 즉시 배너로 보여주기 위함
     * (기존엔 분석을 한 번 돌려야만 경고가 채워져서 사용자가 밀린 걸 놓치기 쉬웠음).
     */
    public String checkPriceDataFreshness() {
        return buildStaleWarning(LocalDate.now());
    }

    public String buildStaleWarning(LocalDate today) {
        LocalDate latestPriceDate = priceHistoryRepository.findLatestTradeDateAcrossAll();
        if (latestPriceDate == null) return null;

        long staleDays = tradingDaysAfter(latestPriceDate, today);
        if (staleDays < STALE_PRICE_WARNING_DAYS) return null;

        return String.format(
                "가격 데이터가 %d거래일 전(%s) 것입니다. 먼저 시세 수집을 하는 것을 권장합니다.",
                staleDays, latestPriceDate);
    }

    /** from 다음 날부터 today까지 거래일 수 - 데이터가 몇 거래일 밀렸는지. 화면 밀림 표시(JS)도 이 값을 받아 쓴다. */
    public static long tradingDaysAfter(LocalDate from, LocalDate today) {
        return from.datesUntil(today.plusDays(1)).skip(1).filter(RecommendationService::isTradingDay).count();
    }

    /** 주말·KRX 휴장일이 아니면 거래일. TagService의 거래일 계산도 이걸 쓴다. */
    public static boolean isTradingDay(LocalDate date) {
        return switch (date.getDayOfWeek()) {
            case SATURDAY, SUNDAY -> false;
            default -> !KRX_HOLIDAYS.contains(date);
        };
    }

    /**
     * 화면 가격 기준일 문구. price_history는 확정 종가만 저장하므로 priceDate가 오늘이면 오늘 장 마감 종가다.
     * 오늘이 주말·휴장일이거나 아직 오늘 종가가 없으면 직전 거래일 종가 기준 - 거래일 판단은 isTradingDay 그대로.
     * 그보다 오래됐으면 "직전 거래일"이라 부르지 않는다(밀림 경고는 staleDataBanner가 따로 띄운다).
     */
    public static String priceBasisLabel(LocalDate priceDate, LocalDate today) {
        if (priceDate == null) return null;
        if (priceDate.equals(today)) return "가격 기준일: " + priceDate;
        LocalDate prev = tradingDaysBefore(today, 1);
        return priceDate.equals(prev)
                ? "직전 거래일(" + priceDate + ") 종가 기준"
                : "가격 기준일: " + priceDate + " (최근 거래일 종가 아님)";
    }

    /** today에서 거래일 n개를 거슬러 간 날짜. 뉴스 lookback 창 시작일 - 연휴·주말에도 거래일 n개만큼 뉴스를 본다. */
    public static LocalDate tradingDaysBefore(LocalDate today, int n) {
        LocalDate d = today;
        for (int i = 0; i < n; i++) {
            d = d.minusDays(1);
            while (!isTradingDay(d)) d = d.minusDays(1);
        }
        return d;
    }

    private LocalDate newsWindowStart(LocalDate today) {
        return tradingDaysBefore(today, appProperties.getAnalysis().getNewsLookbackDays());
    }

    @Transactional
    public void analyzeStock(Stock stock, LocalDate today) {
        analyzeStock(stock, today, new AtomicInteger(), new AtomicInteger(), new AtomicInteger());
    }

    @Transactional
    public void analyzeStock(Stock stock, LocalDate today,
                              AtomicInteger sentimentAnalyzed, AtomicInteger sentimentFallback,
                              AtomicInteger newsFailed) {
        String ticker = stock.getTicker();

        List<PriceHistory> prices = priceHistoryRepository.findByTickerOrderByTradeDateAsc(ticker);
        TechnicalIndicatorResult techResult = technicalAnalysisService.analyze(prices);
        saveTechnicalScore(ticker, today, techResult);

        SentimentOutcome sentimentOutcome = analyzeNewsSentiment(stock, today, sentimentAnalyzed, sentimentFallback, newsFailed);
        double avgSentiment = sentimentOutcome.avgScore();

        AppProperties.Analysis analysis = appProperties.getAnalysis();
        double finalScore = (techResult.getTechnicalScore() * analysis.getWeightTechnical())
                + (sentimentToScale100(avgSentiment) * analysis.getWeightSentiment());
        finalScore = Math.max(0, Math.min(100, finalScore));

        String recommendation = toRecommendation(finalScore);
        String nuance = toRecommendationNuance(recommendation, finalScore);
        Double materialNewsScore = strongestRecentNewsScore(ticker, today);
        String reason = buildReason(techResult, avgSentiment, sentimentOutcome.fallbackUsed(), materialNewsScore == null);

        saveRecommendation(stock, today, techResult.getTechnicalScore(),
                avgSentiment, sentimentOutcome.fallbackUsed(), finalScore, techResult.getRiseProbability(),
                techResult.getProbabilitySource(), techResult.getProbabilityHorizonDays(),
                techResult.getNotableHorizonDays(), techResult.getNotableHorizonProbability(),
                techResult.getNotableHorizonApproxDate(),
                techResult.getNotableFallHorizonDays(), techResult.getNotableFallHorizonProbability(),
                techResult.getNotableFallHorizonApproxDate(),
                technicalAnalysisService.momentum12m(prices),
                technicalAnalysisService.volatility60(prices),
                technicalAnalysisService.high52wGap(prices),
                stock.getIssuance252(),
                materialNewsScore,
                prices.isEmpty() ? null : prices.get(prices.size() - 1).getTradeDate(),
                recommendation, nuance, reason);
    }

    private void saveTechnicalScore(String ticker, LocalDate today, TechnicalIndicatorResult r) {
        TechnicalScore entity = technicalScoreRepository
                .findByTickerAndCalcDate(ticker, today)
                .orElse(new TechnicalScore());

        entity.setTicker(ticker);
        entity.setCalcDate(today);
        entity.setMa5(r.getMa5());
        entity.setMa20(r.getMa20());
        entity.setMa60(r.getMa60());
        entity.setRsi(r.getRsi());
        entity.setMacd(r.getMacd());
        entity.setMacdSignal(r.getMacdSignal());
        entity.setMacdHistogram(r.getMacdHistogram());
        entity.setBbUpper(r.getBbUpper());
        entity.setBbLower(r.getBbLower());
        entity.setBbPercentB(r.getBbPercentB());
        entity.setVolumeRatio(r.getVolumeRatio());
        entity.setObvTrend(r.getObvTrend());
        entity.setTechnicalScore(r.getTechnicalScore());
        entity.setRiseProbability(r.getRiseProbability());
        entity.setProbabilitySource(r.getProbabilitySource());
        entity.setProbabilityHorizonDays(r.getProbabilityHorizonDays());
        entity.setNotableHorizonDays(r.getNotableHorizonDays());
        entity.setNotableHorizonProbability(r.getNotableHorizonProbability());
        entity.setNotableHorizonApproxDate(r.getNotableHorizonApproxDate() == null ? null : LocalDate.parse(r.getNotableHorizonApproxDate()));
        entity.setTechnicalReason(r.getTechnicalReason());

        technicalScoreRepository.save(entity);
    }

    /** analyzeNewsSentiment의 결과 - 평균 점수와, 그 중 하나 이상이 오류 폴백이었는지 여부. */
    private record SentimentOutcome(double avgScore, boolean fallbackUsed) {}

    private static final int NEWS_CATCHUP_MAX_PAGES = 10;

    private SentimentOutcome analyzeNewsSentiment(Stock stock, LocalDate today,
                                                   AtomicInteger sentimentAnalyzed, AtomicInteger sentimentFallback,
                                                   AtomicInteger newsFailed) {
        int maxNews = appProperties.getAnalysis().getNewsPerStock();
        // 앱이 꺼져 있어 마지막 수집일이 어제보다 오래됐으면 그 이후 기사를 페이지를 넘겨 메운다 (이력이 없으면 기존대로 최근 N건만)
        LocalDate lastNews = newsSentimentRepository.findLatestNewsDate(stock.getTicker());
        boolean catchUp = lastNews != null && lastNews.isBefore(today.minusDays(1));
        List<NewsArticle> fetched;
        try {
            fetched = catchUp
                    ? newsCollectorService.fetchNewsSince(stock.getTicker(), lastNews, NEWS_CATCHUP_MAX_PAGES)
                    : newsCollectorService.fetchRecentNews(stock.getTicker(), maxNews);
        } catch (Exception e) {
            // 뉴스만 실패한 것 - 추천은 최근 평균으로 저장하고, 뉴스는 저장 안 해 다음 회차가 같은 since로 다시 메운다
            log.warn("뉴스 수집 실패, 최근 평균으로 대체 (ticker={}): {}", stock.getTicker(), e.getMessage());
            newsFailed.incrementAndGet();
            return lookbackAverage(stock.getTicker(), today, true);
        }
        // 네이버는 기사 전문에 종목명이 한 번만 나와도(광고·안내 문구 포함) 종목 뉴스로 묶는다 - 제목·본문 앞부분에
        // 종목명이 없는 기사는 감성점수와 재료성 태그에 섞이지 않게 LLM 호출 전에 버린다 (NewsRelevance 참고)
        List<NewsArticle> articles = fetched.stream()
                .filter(a -> NewsRelevance.isRelevant(stock.getName(), a.getHeadline(), a.getBody()))
                .toList();
        if (articles.size() < fetched.size()) {
            log.info("종목과 무관한 뉴스 제외: 종목={}, {}건 → {}건", stock.getTicker(), fetched.size(), articles.size());
        }
        // 평소 실행이 봤을 표본 = 네이버 응답 순서(최신순) 앞 maxNews건 (fetchRecentNews와 같은 기준, 관련성 필터는 그 뒤).
        // 따라잡기로 더 받은 기사는 보관만 하고(backfilled) 평균·재료성 태그에는 안 넣어 날마다 표본 크기가 같게 한다.
        // NewsArticle은 equals가 없어 contains는 같은 객체인지로 본다 (dedup도 같은 객체를 돌려준다)
        List<NewsArticle> usualSample = fetched.subList(0, Math.min(maxNews, fetched.size()));

        // 받은 기사가 전부 종목과 무관하면 "오늘 새 표본 없음"이다 - 감성 0으로 단정하지 않고 아래 count == 0과 같게
        // 최근 lookback 평균을 쓴다. lookback에도 뉴스가 없으면 material_news_score가 null이라 화면엔 NO_NEWS로 나온다
        if (articles.isEmpty()) return lookbackAverage(stock.getTicker(), today, false);

        List<NewsArticle> toAnalyze = articles.stream()
                .filter(article -> !newsSentimentRepository.existsByTickerAndHeadlineAndDate(
                        stock.getTicker(), article.getHeadline(), article.getDate()))
                .toList();

        // 여러 언론사가 같은 사건을 토씨만 다르게 보도한 헤드라인을 LLM 호출 전에 걸러낸다
        // (완전 일치 dedup만으로는 못 잡음 - 토큰 절약을 위해 배치 구성 이전 단계에서 처리)
        toAnalyze = newsDeduplicationService.filterSimilarDuplicates(stock.getTicker(), toAnalyze);

        double sum = 0;
        int count = 0;
        boolean fallbackUsed = false;
        // 따라잡기로 메운 옛 기사는 저장만 하고 오늘 평균에는 lookback 기간 안 기사만 넣는다
        LocalDate windowStart = newsWindowStart(today);

        if (!toAnalyze.isEmpty()) {
            List<SentimentResult> sentiments = sentimentAnalysisService.analyzeBatch(
                    stock.getName(), toAnalyze);
            long fallbacks = sentiments.stream().filter(SentimentResult::isFallback).count();
            sentimentAnalyzed.addAndGet(sentiments.size());
            sentimentFallback.addAndGet((int) fallbacks);

            // 따라잡기 중 일부 청크만 저장되면 최신 뉴스 날짜가 뛰어 폴백된 옛 기사는 영영 다시 안 받는다 - 통째로 버린다
            if (catchUp && fallbacks > 0) {
                log.warn("따라잡기 감성분석 폴백 {}건 - 이번 회차 뉴스 저장 안 함 (ticker={})", fallbacks, stock.getTicker());
                newsFailed.incrementAndGet();
                return lookbackAverage(stock.getTicker(), today, true);
            }

            for (int i = 0; i < toAnalyze.size(); i++) {
                NewsArticle article = toAnalyze.get(i);
                SentimentResult sentiment = sentiments.get(i);

                NewsSentiment entity = new NewsSentiment();
                entity.setTicker(stock.getTicker());
                entity.setNewsDate(article.getDate());
                entity.setPublishedAt(article.getPublishedAt());
                entity.setHeadline(article.getHeadline());
                entity.setUrl(article.getUrl());
                entity.setSentimentScore(sentiment.getScore());
                entity.setSentimentLabel(sentiment.getLabel());
                entity.setSummary(sentiment.getSummary());
                entity.setAnalyzedAt(LocalDateTime.now());
                boolean backfilled = !usualSample.contains(article);
                entity.setBackfilled(backfilled);
                // 오류 폴백(파싱 실패·API 오류)은 저장하지 않는다 - 저장하면 exists 체크에 걸려 다시 분석되지 않는다
                if (!sentiment.isFallback()) newsSentimentRepository.save(entity);

                if (!backfilled && !article.getDate().isBefore(windowStart)) {
                    sum += sentiment.getScore();
                    count++;
                    fallbackUsed = fallbackUsed || sentiment.isFallback();
                }
            }
        }

        if (count == 0) {
            // ponytail: 이 경로(오늘 새 뉴스 없음 -> 최근 lookback 평균 재사용)는 과거에 저장된
            // NewsSentiment가 그 자체로 오류 폴백이었는지는 구분하지 않는다. news_sentiment에도
            // fallback 플래그를 추가해 여기서 걸러내는 게 이상적이지만, 지금 문제가 된 경로(위의
            // 신규 분석 실패)보다 영향이 작아 우선순위를 낮췄다 - 필요해지면 추가.
            return lookbackAverage(stock.getTicker(), today, false);
        }

        return new SentimentOutcome(sum / count, fallbackUsed);
    }

    private SentimentOutcome lookbackAverage(String ticker, LocalDate today, boolean fallbackUsed) {
        double avg = newsSentimentRepository.findScoredByTickerSince(ticker, newsWindowStart(today)).stream()
                .mapToDouble(NewsSentiment::getSentimentScore).average().orElse(0.0);
        return new SentimentOutcome(avg, fallbackUsed);
    }

    /** 최근 lookback 뉴스 중 |감성점수|가 가장 큰 값(부호 포함), 없으면 null - 태그 NEWS_POS/NEG 입력. */
    private Double strongestRecentNewsScore(String ticker, LocalDate today) {
        return newsSentimentRepository.findScoredByTickerSince(ticker, newsWindowStart(today)).stream()
                .map(NewsSentiment::getSentimentScore)
                .filter(java.util.Objects::nonNull)
                .max(java.util.Comparator.comparingDouble(Math::abs))
                .orElse(null);
    }

    /** 감성분석 실패율이 비정상적으로 높으면(대규모 API 장애 가능성) 눈에 띄게 경고한다.
     * 2026-06-27~07-23 API 장애로 638건이 조용히 오류 폴백값으로 저장됐던 사고 이후 추가. */
    private static final double ABNORMAL_FALLBACK_RATE = 0.5;
    private static final int MIN_SAMPLES_FOR_RATE_CHECK = 10;

    private void warnIfSentimentFailureRateAbnormal(int analyzed, int fallback) {
        if (analyzed < MIN_SAMPLES_FOR_RATE_CHECK) return;
        double rate = (double) fallback / analyzed;
        if (rate < ABNORMAL_FALLBACK_RATE) return;
        log.warn("!!! 감성분석 실패율 비정상 - {}건 중 {}건({}%)이 오류 폴백값입니다. "
                        + "LLM API 키/크레딧/레이트리밋을 확인하세요. 이 상태로 쌓인 recommendations는 "
                        + "sentimentDataQuality=FALLBACK으로 표시됩니다.",
                analyzed, fallback, Math.round(rate * 100));
    }

    private double sentimentToScale100(double sentiment) {
        return (sentiment + 1.0) / 2.0 * 100.0;
    }

    // HOLD 구간을 40~60(폭 20)에서 45~55(폭 10)로 좁힘 - 기존엔 실제 DB 데이터의 80%가
    // HOLD로 몰려서 "중립"만 계속 뜨는 문제가 있었음. BUY/SELL은 그만큼 넓어짐(각 15→20).
    private static final double STRONG_BUY_THRESHOLD = 75;
    private static final double BUY_THRESHOLD = 55;
    private static final double HOLD_THRESHOLD = 45;
    private static final double SELL_THRESHOLD = 25;

    // HOLD 안에서 50점 대비 "판단 보류"로 볼 중립 구간의 반폭 (50 ± NUANCE_NEUTRAL_BAND)
    private static final double NUANCE_NEUTRAL_BAND = 2;

    private String toRecommendation(double score) {
        if (score >= STRONG_BUY_THRESHOLD) return "STRONG_BUY";
        if (score >= BUY_THRESHOLD) return "BUY";
        if (score >= HOLD_THRESHOLD) return "HOLD";
        if (score >= SELL_THRESHOLD) return "SELL";
        return "STRONG_SELL";
    }

    /** HOLD로 분류된 경우에만 50점 대비 어느 쪽에 가까운지 세분화, 그 외엔 null. */
    private String toRecommendationNuance(String recommendation, double score) {
        if (!"HOLD".equals(recommendation)) return null;
        double diff = score - 50;
        if (Math.abs(diff) <= NUANCE_NEUTRAL_BAND) return "UNCERTAIN";
        return diff > 0 ? "SLIGHTLY_POSITIVE" : "SLIGHTLY_NEGATIVE";
    }

    private String buildReason(TechnicalIndicatorResult tech, double avgSentiment, boolean fallback, boolean noNews) {
        String sentimentDesc;
        // 감성 0은 이 두 경우 측정값이 아니라 채운 값이라 "중립적"이라고 쓰지 않는다 (Recommendation.sentimentStatus와 같은 기준)
        if (fallback)                 sentimentDesc = "뉴스는 일시적으로 분석하지 못했습니다.";
        else if (noNews)              sentimentDesc = "최근 종목 관련 뉴스가 없습니다.";
        else if (avgSentiment > 0.3)       sentimentDesc = "최근 뉴스 흐름은 긍정적입니다.";
        else if (avgSentiment < -0.3) sentimentDesc = "최근 뉴스 흐름은 부정적입니다.";
        else                          sentimentDesc = "최근 뉴스 흐름은 중립적입니다.";
        return tech.getTechnicalReason() + " " + sentimentDesc;
    }

    private void saveRecommendation(Stock stock, LocalDate today, double techScore,
                                    double sentimentScore, boolean sentimentFallbackUsed, double finalScore,
                                    double riseProbability, String probabilitySource,
                                    Integer probabilityHorizonDays,
                                    Integer notableHorizonDays, Double notableHorizonProbability,
                                    String notableHorizonApproxDate,
                                    Integer notableFallHorizonDays, Double notableFallHorizonProbability,
                                    String notableFallHorizonApproxDate, Double momentum12m,
                                    Double vol60, Double high52wGap, Double issuance252, Double materialNewsScore,
                                    LocalDate priceDate,
                                    String recommendation, String recommendationNuance, String reason) {
        Recommendation entity = recommendationRepository
                .findHistoryByTicker(stock.getTicker())
                .stream()
                .filter(r -> r.getRecDate().equals(today))
                .findFirst()
                .orElse(new Recommendation());

        entity.setTicker(stock.getTicker());
        entity.setRecDate(today);
        entity.setName(stock.getName());
        entity.setMarket(stock.getMarket());
        entity.setTechnicalScore(round2(techScore));
        entity.setSentimentScore(round2(sentimentScore));
        entity.setSentimentDataQuality(sentimentFallbackUsed ? "FALLBACK" : "OK");
        entity.setFinalScore(round2(finalScore));
        entity.setPriceDate(priceDate);
        entity.setRiseProbability(round2(riseProbability));
        entity.setProbabilitySource(probabilitySource);
        entity.setProbabilityHorizonDays(probabilityHorizonDays);
        entity.setNotableHorizonDays(notableHorizonDays);
        entity.setNotableHorizonProbability(notableHorizonProbability);
        entity.setNotableHorizonApproxDate(notableHorizonApproxDate == null ? null : LocalDate.parse(notableHorizonApproxDate));
        entity.setNotableFallHorizonDays(notableFallHorizonDays);
        entity.setNotableFallHorizonProbability(notableFallHorizonProbability);
        entity.setNotableFallHorizonApproxDate(notableFallHorizonApproxDate == null ? null : LocalDate.parse(notableFallHorizonApproxDate));
        entity.setMomentum12m(momentum12m);
        entity.setVol60(vol60);
        entity.setHigh52wGap(high52wGap);
        entity.setIssuance252(issuance252);
        entity.setDartBuybackDt(stock.getDartBuybackDt());
        entity.setDartDilutionDt(stock.getDartDilutionDt());
        entity.setDartCheckedDt(stock.getDartCheckedDt());
        entity.setMaterialNewsScore(materialNewsScore);
        entity.setRecommendation(recommendation);
        entity.setRecommendationNuance(recommendationNuance);
        entity.setReason(reason);

        recommendationRepository.save(entity);
    }

    private double round2(double v) {
        return Math.round(v * 100.0) / 100.0;
    }
}

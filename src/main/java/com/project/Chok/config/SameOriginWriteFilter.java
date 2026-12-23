package com.project.Chok.config;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;
import java.net.URI;
import java.util.Set;

/**
 * 다른 사이트에서 보낸 쓰기 요청(POST 등)을 막는다 (CSRF, 2026-12-23).
 * 대시보드는 로그인이 없어서, 이 PC 브라우저로 연 아무 페이지나 /api/collection/run을 몰래 부를 수 있었다
 * (OpenAI 비용, 그날 태그 기록 덮어쓰기). 브라우저가 붙이는 Sec-Fetch-Site·Origin으로 판단하고,
 * 둘 다 없는 요청(curl·스크립트)은 통과시킨다.
 */
@Component
public class SameOriginWriteFilter extends OncePerRequestFilter {

    private static final Set<String> SAFE_METHODS = Set.of("GET", "HEAD", "OPTIONS");

    @Override
    protected void doFilterInternal(HttpServletRequest req, HttpServletResponse res, FilterChain chain)
            throws ServletException, IOException {
        if (!SAFE_METHODS.contains(req.getMethod()) && isCrossSite(req)) {
            res.sendError(HttpServletResponse.SC_FORBIDDEN, "cross-site request blocked");
            return;
        }
        chain.doFilter(req, res);
    }

    static boolean isCrossSite(HttpServletRequest req) {
        String site = req.getHeader("Sec-Fetch-Site");
        if (site != null) return !site.equals("same-origin") && !site.equals("none");
        String origin = req.getHeader("Origin");
        if (origin == null) return false;
        try {
            return !URI.create(origin).getAuthority().equalsIgnoreCase(req.getHeader("Host"));
        } catch (RuntimeException e) {
            return true;   // "null" 등 해석 못 하는 Origin
        }
    }
}

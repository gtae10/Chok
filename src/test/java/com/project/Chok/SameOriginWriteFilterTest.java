package com.project.Chok;

import com.project.Chok.config.SameOriginWriteFilter;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockFilterChain;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

import static org.junit.jupiter.api.Assertions.assertEquals;

class SameOriginWriteFilterTest {

    private int status(String method, String... headers) throws Exception {
        MockHttpServletRequest req = new MockHttpServletRequest(method, "/api/collection/run");
        req.addHeader("Host", "127.0.0.1:8080");
        for (int i = 0; i < headers.length; i += 2) req.addHeader(headers[i], headers[i + 1]);
        MockHttpServletResponse res = new MockHttpServletResponse();
        new SameOriginWriteFilter().doFilter(req, res, new MockFilterChain());
        return res.getStatus();
    }

    @Test
    void blocksCrossSitePost() throws Exception {
        assertEquals(403, status("POST", "Sec-Fetch-Site", "cross-site"));
        assertEquals(403, status("POST", "Sec-Fetch-Site", "same-site"));
        assertEquals(403, status("POST", "Origin", "https://evil.example"));
        assertEquals(403, status("POST", "Origin", "null"));
    }

    @Test
    void allowsDashboardScriptsAndReads() throws Exception {
        assertEquals(200, status("POST", "Sec-Fetch-Site", "same-origin", "Origin", "http://127.0.0.1:8080"));
        assertEquals(200, status("POST", "Origin", "http://127.0.0.1:8080"));
        assertEquals(200, status("POST"));   // curl·스크립트
        assertEquals(200, status("GET", "Sec-Fetch-Site", "cross-site"));
    }
}

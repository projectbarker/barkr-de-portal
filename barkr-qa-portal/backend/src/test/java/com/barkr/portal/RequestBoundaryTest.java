package com.barkr.portal;

import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import jakarta.servlet.ServletException;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.slf4j.MDC;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import static org.junit.jupiter.api.Assertions.*;

class RequestBoundaryTest {
    @Test void apiErrorsHaveTraceableServerReferencesWithoutLoggingSecrets() throws Exception {
        var request = new MockHttpServletRequest("POST", "/api/auth/users");
        request.addHeader("X-Request-ID", "untrusted-client-id");
        request.addHeader("X-Client-Request-ID", "WEB-11111111-2222-3333-4444-555555555555");
        request.addHeader("X-CSRF-TOKEN", "secret-csrf"); request.setContent("secret-password".getBytes());
        var response = new MockHttpServletResponse();
        Logger logger = (Logger) LoggerFactory.getLogger(RequestBoundary.class);
        var appender = new ListAppender<ILoggingEvent>(); appender.start(); logger.addAppender(appender);
        MDC.put(RequestBoundary.REQUEST_ID, "previous-context");
        try {
            new RequestBoundary().doFilter(request, response, (req, res) -> {
                assertEquals(response.getHeader("X-Request-ID"), MDC.get(RequestBoundary.REQUEST_ID));
                response.setStatus(400);
            });
            String reference = response.getHeader("X-Request-ID");
            assertNotNull(reference); assertTrue(reference.matches("REQ-[0-9a-f-]{36}")); assertEquals(reference, request.getAttribute(RequestBoundary.REQUEST_ID));
            assertEquals("previous-context", MDC.get(RequestBoundary.REQUEST_ID));
            String logged = appender.list.stream().map(ILoggingEvent::getFormattedMessage).reduce("", String::concat);
            assertTrue(logged.contains(reference)); assertTrue(logged.contains("WEB-11111111-2222-3333-4444-555555555555"));
            assertFalse(logged.contains("secret-password")); assertFalse(logged.contains("secret-csrf"));
        } finally { logger.detachAppender(appender); appender.stop(); MDC.remove(RequestBoundary.REQUEST_ID); }
    }
    @Test void rejectedCrossOriginRequestsStillHaveAReferenceAndCannotReachTheHandler() throws Exception {
        var request = new MockHttpServletRequest("POST", "/api/runs"); request.addHeader("Origin", "https://untrusted.example");
        var response = new MockHttpServletResponse();
        new RequestBoundary().doFilter(request, response, (req, res) -> fail("Cross-origin request must remain blocked"));
        assertEquals(403, response.getStatus()); assertNotNull(response.getHeader("X-Request-ID"));
    }
    @Test void exceptionsRetainTheirCauseAndDoNotLeakRequestContextIntoTheNextRequest() {
        var request = new MockHttpServletRequest("GET", "/api/reports"); var response = new MockHttpServletResponse();
        assertThrows(ServletException.class, () -> new RequestBoundary().doFilter(request, response, (req, res) -> { throw new ServletException("internal failure"); }));
        assertNotNull(response.getHeader("X-Request-ID")); assertNull(MDC.get(RequestBoundary.REQUEST_ID));
    }
}

package com.barkr.portal;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;
import java.net.URI;
import java.util.Set;

@Component
@org.springframework.core.annotation.Order(org.springframework.boot.autoconfigure.security.SecurityProperties.DEFAULT_FILTER_ORDER - 1)
public class RequestBoundary extends OncePerRequestFilter {
    static final String REQUEST_ID = "portal.requestId";
    private static final org.slf4j.Logger LOG = org.slf4j.LoggerFactory.getLogger(RequestBoundary.class);
    @Override protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain) throws ServletException, IOException {
        response.setHeader("X-Content-Type-Options", "nosniff");
        response.setHeader("X-Frame-Options", "DENY");
        boolean api = request.getRequestURI().startsWith(request.getContextPath() + "/api/");
        String reference = api ? "REQ-" + java.util.UUID.randomUUID() : "";
        String previous = org.slf4j.MDC.get(REQUEST_ID);
        if (api) { request.setAttribute(REQUEST_ID, reference); response.setHeader("X-Request-ID", reference); org.slf4j.MDC.put(REQUEST_ID, reference); }
        int failedStatus = 0;
        try {
            if (api) {
                response.setHeader("Cache-Control", "no-store");
                if (!Set.of("GET", "HEAD", "OPTIONS").contains(request.getMethod())) {
                    String origin = request.getHeader("Origin");
                    if (origin != null && !allowed(origin, request)) {
                        response.sendError(403, "Cross-origin execution requests are not allowed.");
                        return;
                    }
                }
            }
            chain.doFilter(request, response);
        } catch (IOException | ServletException | RuntimeException | Error failure) { failedStatus = 500; throw failure; }
        finally {
            if (api) {
                int status = failedStatus == 0 ? response.getStatus() : failedStatus;
                String client = request.getHeader("X-Client-Request-ID");
                if (client == null || !client.matches("WEB-[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")) client = "";
                String route = request.getRequestURI(); route = route.substring(0, Math.min(240, route.length())).replaceAll("[\\r\\n\\t]", "");
                if (status >= 400) LOG.warn("Portal request failed: reference={} client={} method={} route={} status={}", reference, client, request.getMethod(), route, status);
                else if (!Set.of("GET", "HEAD", "OPTIONS").contains(request.getMethod())) LOG.info("Portal request completed: reference={} client={} method={} route={} status={}", reference, client, request.getMethod(), route, status);
                if (previous == null) org.slf4j.MDC.remove(REQUEST_ID); else org.slf4j.MDC.put(REQUEST_ID, previous);
            }
        }
    }

    static boolean allowed(String origin, HttpServletRequest request) {
        try {
            URI uri = URI.create(origin);
            int port = uri.getPort() < 0 ? ("https".equals(uri.getScheme()) ? 443 : 80) : uri.getPort();
            if (uri.getScheme() == null || uri.getHost() == null || !Set.of("http", "https").contains(uri.getScheme())) return false;
            return (uri.getScheme().equals(request.getScheme()) && uri.getHost().equals(request.getServerName()) && port == request.getServerPort())
                    || ("http".equals(uri.getScheme()) && Set.of("localhost", "127.0.0.1").contains(uri.getHost()) && port == 4200);
        } catch (IllegalArgumentException e) { return false; }
    }
}

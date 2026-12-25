package com.barkr.portal;

import jakarta.servlet.*;
import jakarta.servlet.http.*;
import org.springframework.security.access.AccessDeniedException;
import org.springframework.security.core.AuthenticationException;
import org.springframework.web.filter.OncePerRequestFilter;
import java.io.IOException;
import java.util.regex.*;

/** Records mutations once, including rejected/failed attempts, without reading request bodies. */
final class ActivityAuditFilter extends OncePerRequestFilter {
    private static final Pattern RUN = Pattern.compile("/api/runs/([^/]+)/(restart|rerun|resume|cancel|corrections|pending|final-dataset)");
    private static final Pattern IGNORE = Pattern.compile("/api/reports/([^/]+)/findings/[0-9]+/ignore");
    private final ActivityLog log;
    ActivityAuditFilter(ActivityLog log) { this.log = log; }
    @Override protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain) throws ServletException, IOException {
        String path = request.getRequestURI().substring(request.getContextPath().length()), method = request.getMethod();
        String action = "", runId = "", target = "";
        Matcher run = RUN.matcher(path), ignore = IGNORE.matcher(path);
        if (method.equals("POST") && path.equals("/api/runs")) action = "RUN_STARTED";
        else if (run.matches() && ((method.equals("PUT") && run.group(2).equals("corrections")) || (method.equals("POST") && !run.group(2).equals("corrections")))) {
            runId = run.group(1);
            action = switch (run.group(2)) { case "resume" -> "RUN_RESUMED"; case "cancel" -> "RUN_CANCELLED"; case "pending" -> "RUN_SENT_TO_PENDING"; case "final-dataset" -> "RUN_SENT_TO_FINAL_DATASET"; case "corrections" -> "CORRECTIONS_SAVED"; default -> "RUN_RERUN"; };
        } else if (method.equals("PUT") && ignore.matches()) { action = "FINDINGS_UPDATED"; target = ignore.group(1); }
        else if (method.equals("POST") && path.equals("/api/auth/users")) action = "USER_CREATED";
        else if (method.equals("PUT") && path.startsWith("/api/auth/users/")) { action = "USER_UPDATED"; target = path.substring("/api/auth/users/".length()); }
        if (action.isEmpty()) { chain.doFilter(request, response); return; }
        log.begin(action, runId, target);
        ActivityLog.detail("requestId", request.getAttribute(RequestBoundary.REQUEST_ID));
        int failedStatus = 0;
        try { chain.doFilter(request, response); }
        catch (IOException | ServletException | RuntimeException | Error failure) {
            failedStatus = failureStatus(failure);
            throw failure;
        } finally { log.finish(failedStatus == 0 ? response.getStatus() : failedStatus); }
    }
    private static int failureStatus(Throwable failure) {
        for (int depth = 0; failure != null && depth < 10; depth++, failure = failure.getCause()) {
            if (failure instanceof AccessDeniedException) return 403;
            if (failure instanceof AuthenticationException) return 401;
            if (failure instanceof org.springframework.web.server.ResponseStatusException status) return status.getStatusCode().value();
        }
        return 500;
    }
}

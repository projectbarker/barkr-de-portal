package com.barkr.portal;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.springframework.security.authentication.AnonymousAuthenticationToken;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;

/** Per-request ownership checks. Background workers have no request authentication;
 * the HTTP security chain requires an authenticated session for all protected routes. */
final class RunVisibility {
    private RunVisibility() {}
    static Authentication authentication() { return SecurityContextHolder.getContext().getAuthentication(); }
    static boolean signedIn() {
        var auth = authentication();
        return auth != null && auth.isAuthenticated() && !(auth instanceof AnonymousAuthenticationToken);
    }
    private static boolean role(String name) {
        return signedIn() && authentication().getAuthorities().stream().anyMatch(authority -> authority.getAuthority().equals(name));
    }
    static boolean canViewUnowned() { return authentication() == null || role("ROLE_ADMIN"); }
    static boolean canView(JsonNode record) {
        return canViewUnowned() || (record != null && role("ROLE_QA") && record.hasNonNull("startedBy")
                && record.path("startedBy").asText().equals(authentication().getName()));
    }
    static void recordStarter(ObjectNode record) {
        if (signedIn()) record.put("startedBy", authentication().getName());
    }
}

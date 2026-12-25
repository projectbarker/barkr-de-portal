package com.barkr.portal;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.server.ResponseStatusException;
import java.nio.file.*;
import java.time.Instant;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;

class ActivityLogTest {
    @TempDir Path temporary;
    final ObjectMapper json = new ObjectMapper();
    @AfterEach void clear() { SecurityContextHolder.clearContext(); }
    void actor(String user) {
        SecurityContextHolder.getContext().setAuthentication(UsernamePasswordAuthenticationToken.authenticated(user, null, List.of(new SimpleGrantedAuthority("ROLE_ADMIN"))));
    }
    ActivityLog store() { return new ActivityLog(json, temporary.toString()); }
    void record(ActivityLog log, String user, String action, String run, int status) {
        actor(user); log.begin(action, run, ""); log.finish(status);
    }

    @Test void eventsSurviveRestartAndCaptureTheActingAccountInsteadOfTheRunOwner() throws Exception {
        var log = store(); actor("ajay@barkr.ai");
        log.begin("RUN_RESUMED", "RUN-ONE", "");
        ActivityLog.run(json.createObjectNode().put("id", "RUN-ONE").put("filename", "artwork.json").put("startedBy", "someone-else@barkr.ai"));
        ActivityLog.detail("stage", "qa");
        SecurityContextHolder.clearContext(); log.finish(202);
        var data = store().query("", "", "", "", "", 1, 25);
        assertEquals(1, data.path("total").asInt());
        var event = data.path("rows").get(0);
        assertEquals("ajay@barkr.ai", event.path("user").asText());
        assertEquals("ADMIN", event.path("role").asText());
        assertEquals("qa", event.path("details").path("stage").asText());
        assertEquals("artwork.json", event.path("filename").asText());
        assertEquals("SUCCEEDED", event.path("outcome").asText());
        assertDoesNotThrow(() -> Instant.parse(event.path("at").asText()));
    }

    @Test void filtersAndPaginationReadOnlyTheRequestedPageWithoutDiscardingOtherEvents() throws Exception {
        var log = store();
        for (int i = 0; i < 27; i++) record(log, "alice@barkr.ai", "RUN_STARTED", "RUN-ONE", 202);
        record(log, "bob@barkr.ai", "RUN_CANCELLED", "RUN-TWO", 200);
        var page = log.query("ALICE@BARKR.AI", "RUN_STARTED", "one", "", "", 2, 25);
        assertEquals(27, page.path("total").asInt()); assertEquals(2, page.path("rows").size());
        assertEquals(2, page.path("pages").asInt());
        assertEquals(28, log.query("", "", "", "", "", 1, 25).path("total").asInt());
        assertEquals(0, log.query("alice", "RUN_CANCELLED", "", "", "", 1, 25).path("total").asInt());
        String future = Instant.now().plusSeconds(86400).toString();
        assertEquals(0, log.query("", "", "", future, "", 1, 25).path("total").asInt());
        assertEquals(0, log.query("", "", "", "", "2000-01-01T00:00:00Z", 1, 25).path("total").asInt());
    }

    @Test void unknownDetailKeysAndSensitiveValuesAreNeverPersisted() throws Exception {
        var log = store(); actor("admin"); log.begin("USER_CREATED", "", "");
        for (String key : List.of("password", "passwordHash", "csrfToken", "setupToken", "user", "requestBody")) ActivityLog.detail(key, "sensitive-test-value");
        ActivityLog.detail("targetUser", "reviewer@barkr.ai"); ActivityLog.detail("role", "QA"); log.finish(200);
        try (var files = Files.walk(temporary)) {
            for (Path file : files.filter(p -> p.toString().endsWith(".json")).toList()) assertFalse(Files.readString(file).contains("sensitive-test-value"));
        }
        var event = log.query("", "", "", "", "", 1, 25).path("rows").get(0);
        assertEquals(2, event.path("details").size());
        ActivityLog.detail("targetUser", "must-not-leak-to-next-request");
        record(log, "other", "USER_UPDATED", "", 403);
        var rows = log.query("other", "", "", "", "", 1, 25).path("rows");
        assertEquals("DENIED", rows.get(0).path("outcome").asText()); assertTrue(rows.get(0).path("details").isEmpty());
    }

    @Test void failedActionsAreDistinctFromDeniedActionsAndWritesNeverOverwriteAnEntry() throws Exception {
        var log = store();
        for (int status : List.of(200, 400, 403, 500)) record(log, "admin", "CORRECTIONS_SAVED", "RUN-ONE", status);
        var data = log.query("", "", "", "", "", 1, 25);
        assertEquals(4, data.path("total").asInt());
        Set<String> ids = new HashSet<>(), outcomes = new HashSet<>();
        data.path("rows").forEach(row -> { ids.add(row.path("id").asText()); outcomes.add(row.path("outcome").asText()); });
        assertEquals(4, ids.size()); assertEquals(Set.of("SUCCEEDED", "FAILED", "DENIED"), outcomes);
    }

    @Test void incompleteAndCorruptFilesCannotBreakTheLogAndUnreadableEntriesAreReported() throws Exception {
        var log = store(); record(log, "admin", "RUN_STARTED", "RUN-ONE", 202);
        Path day;
        try (var files = Files.list(temporary.resolve("activity"))) { day = files.findFirst().orElseThrow(); }
        Files.writeString(day.resolve(".activity-partial.tmp"), "incomplete");
        Files.writeString(day.resolve("0000000000000000000-" + UUID.randomUUID() + ".json"), "broken");
        Files.writeString(day.resolve("0000000000000000000-" + UUID.randomUUID() + ".json"), "{\"action\":\"RUN_STARTED\",\"at\":\"2026-12-23T00:00:00Z\"}");
        var data = log.query("", "", "", "", "", 1, 25);
        assertEquals(1, data.path("total").asInt()); assertEquals(2, data.path("unreadable").asInt()); assertTrue(data.has("warning"));
    }

    @Test void auditStorageFailureDoesNotMisreportTheCompletedActionAsFailed() throws Exception {
        Files.writeString(temporary.resolve("activity"), "not a directory");
        var log = store(); actor("admin"); log.begin("USER_UPDATED", "", "reviewer");
        assertDoesNotThrow(() -> log.finish(200));
        assertTrue(log.query("", "", "", "", "", 1, 25).has("warning"));
    }

    @Test void invalidFiltersFailWithABadRequest() {
        var log = store();
        assertThrows(ResponseStatusException.class, () -> log.query("", "INVALID", "", "", "", 1, 25));
        assertThrows(ResponseStatusException.class, () -> log.query("", "", "", "bad", "", 1, 25));
        assertThrows(ResponseStatusException.class, () -> log.query("", "", "", "", "", 0, 25));
        assertThrows(ResponseStatusException.class, () -> log.query("", "", "", "", "", 1, 101));
        assertThrows(ResponseStatusException.class, () -> log.query("", "", "", "2026-12-24T00:00:00Z", "2026-12-23T00:00:00Z", 1, 25));
    }
}

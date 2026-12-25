package com.barkr.portal;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;
import java.nio.file.*;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@SpringBootTest(properties = {"debug=false", "logging.level.root=WARN"})
@AutoConfigureMockMvc
class RunOwnershipTest {
    static final Path temporary;
    static final String ALICE = "alice@barkr.ai", BOB = "alice@other.test";
    static final String PASSWORD = "Ownership-test-password-489!";
    static final List<String> FIXTURES = List.of("RUN-ALICE", "RUN-BOB", "RUN-ADMIN", "RUN-OLDER");
    static {
        try {
            temporary = Files.createTempDirectory("portal-ownership-test-");
            Files.createDirectories(temporary.resolve("engine/reports"));
            Files.createDirectories(temporary.resolve("engine/input"));
            Files.writeString(temporary.resolve("engine/main.py"), "# never used by the harmless fixture bridge");
            Files.writeString(temporary.resolve("bridge.py"), "# no database or pipeline actions");
            Files.writeString(temporary.resolve("engine/reports/archived.csv"), "status\nPASS\n");
            var json = new ObjectMapper();
            for (int i = 0; i < FIXTURES.size(); i++) {
                String id = FIXTURES.get(i);
                Path dir = temporary.resolve("runtime").resolve(id);
                Files.createDirectories(dir.resolve("artifacts")); Files.createDirectories(dir.resolve("input"));
                ObjectNode run = json.createObjectNode().put("id", id).put("filename", id + ".json").put("mode", "input")
                        .put("asset", "artwork").put("status", "FAILED").put("startedAt", "2026-12-23T15:00:00Z");
                if (i < 3) run.put("startedBy", List.of(ALICE, BOB, "admin").get(i));
                run.putArray("stages"); run.putArray("logs");
                run.putObject("counts").put("records", 1).put("checks", 1).put("passed", 0).put("failed", 1).put("warnings", 0);
                json.writeValue(dir.resolve("run.json").toFile(), run);
                Files.writeString(dir.resolve("input").resolve(id + ".json"), "[{\"ID\":\"one\",\"asset_type\":\"Artwork\"}]");
                Files.writeString(dir.resolve("artifacts/run_summary.csv"), "status,records\nFAILED,1\n");
                Files.writeString(dir.resolve("artifacts/sot_report_original_issues.json"), "[{\"problematic_key\":\"title\",\"issue\":\"Missing title\",\"affected_ids\":[\"one\"]}]");
            }
        } catch (Exception e) { throw new ExceptionInInitializerError(e); }
    }
    @DynamicPropertySource static void properties(DynamicPropertyRegistry p) {
        p.add("portal.runtime-dir", () -> temporary.resolve("runtime").toString());
        p.add("portal.project-dir", () -> temporary.resolve("engine").toString());
        p.add("portal.bridge", () -> temporary.resolve("bridge.py").toString());
    }
    @Autowired MockMvc mvc;
    @Autowired PortalUsers users;
    @Autowired QaService qa;
    @Autowired ObjectMapper json;
    /** Existing files: one shared final dataset in the source bucket. */
    @MockitoBean SourceBucket sourceBucket;
    record Session(MockHttpSession cookie, String csrf) {}
    @BeforeEach void accounts() throws Exception {
        var shared = new SourceBucket.SourceObject("artwork", "Artwork/Final_Dataset/shared.json", 42, 1, "2026-12-18T10:00:00Z");
        org.mockito.Mockito.when(sourceBucket.list(SourceBucket.FINAL)).thenReturn(List.of(shared));
        org.mockito.Mockito.when(sourceBucket.uri(shared)).thenReturn("gs://example-data/Artwork/Final_Dataset/shared.json");
        if (users.setupRequired()) {
            users.setup(json.createObjectNode().put("setupToken", Files.readString(temporary.resolve("runtime/auth/setup-token.txt")))
                    .put("username", "admin").put("password", PASSWORD));
            for (String name : List.of(ALICE, BOB)) users.create(json.createObjectNode().put("username", name).put("password", PASSWORD).put("role", "QA"), "admin");
        }
    }
    Session session(MockHttpSession cookie) throws Exception {
        var request = get("/api/auth/session"); if (cookie != null) request.session(cookie);
        var response = mvc.perform(request).andExpect(status().isOk()).andReturn();
        return new Session((MockHttpSession) response.getRequest().getSession(), json.readTree(response.getResponse().getContentAsString()).path("csrfToken").asText());
    }
    Session login(String username) throws Exception {
        Session anonymous = session(null);
        var response = mvc.perform(post("/api/auth/login").session(anonymous.cookie).header("X-CSRF-TOKEN", anonymous.csrf)
                .param("username", username).param("password", PASSWORD)).andExpect(status().isOk()).andReturn();
        return session((MockHttpSession) response.getRequest().getSession());
    }
    JsonNode read(String path, Session session) throws Exception {
        return json.readTree(mvc.perform(get(path).session(session.cookie)).andExpect(status().isOk()).andReturn().getResponse().getContentAsString());
    }
    Set<String> ids(JsonNode rows, String field) { Set<String> result = new HashSet<>(); rows.forEach(row -> result.add(row.path(field).asText())); return result; }

    @Test void qaListsOnlyOwnRunsAndReportsWhileAdminIncludesHistoricalAndArchivedData() throws Exception {
        Session admin = login("admin"), alice = login(ALICE), bob = login(BOB);
        assertTrue(ids(read("/api/runs", admin), "id").containsAll(FIXTURES));
        for (var entry : Map.of(ALICE, alice, BOB, bob).entrySet()) {
            var runs = read("/api/runs", entry.getValue());
            assertFalse(runs.isEmpty());
            for (var run : runs) assertEquals(entry.getKey(), run.path("startedBy").asText());
            for (var report : read("/api/reports", entry.getValue())) {
                assertEquals(entry.getKey(), report.path("startedBy").asText());
                assertFalse(report.path("legacy").asBoolean());
            }
        }
        var reports = read("/api/reports", admin);
        assertTrue(ids(reports, "runId").containsAll(FIXTURES));
        assertTrue(ids(reports, "runId").contains(""), "Admin retains archived engine reports");
        // Source catalog entries have no owner, so only admins can use these shared originals.
        assertFalse(read("/api/sources?mode=input", admin).isEmpty());
        assertTrue(read("/api/sources?mode=input", alice).isEmpty());
        assertTrue(read("/api/sources?mode=input&folder=pending", alice).isEmpty());
        org.mockito.Mockito.verify(sourceBucket, org.mockito.Mockito.times(1)).list(SourceBucket.FINAL);
        org.mockito.Mockito.verify(sourceBucket, org.mockito.Mockito.never()).list(SourceBucket.PENDING);
        // The ready-to-push notices are for admins only, at the URL and in the service.
        assertEquals(0, read("/api/pending", admin).path("unread").asInt());
        mvc.perform(get("/api/pending").session(alice.cookie)).andExpect(status().isForbidden());
        mvc.perform(post("/api/pending/read").session(alice.cookie).header("X-CSRF-TOKEN", alice.csrf)).andExpect(status().isForbidden());
    }

    @Test void directRunLinksAndEveryReviewMutationRejectOtherUsersAndUnownedHistory() throws Exception {
        Session alice = login(ALICE), admin = login("admin");
        read("/api/runs/RUN-ALICE", alice);
        for (String id : List.of("RUN-BOB", "RUN-ADMIN", "RUN-OLDER")) {
            read("/api/runs/" + id, admin);
            for (String suffix : List.of("", "/review", "/corrected-file"))
                mvc.perform(get("/api/runs/" + id + suffix).session(alice.cookie)).andExpect(status().isNotFound());
            for (String action : List.of("cancel", "rerun"))
                mvc.perform(post("/api/runs/" + id + "/" + action).session(alice.cookie).header("X-CSRF-TOKEN", alice.csrf)
                        .contentType("application/json").content("{\"version\":0}")).andExpect(status().isNotFound());
            for (String action : List.of("restart", "resume", "pending", "final-dataset"))
                mvc.perform(post("/api/runs/" + id + "/" + action).session(alice.cookie).header("X-CSRF-TOKEN", alice.csrf)).andExpect(status().isForbidden());
            mvc.perform(put("/api/runs/" + id + "/corrections").session(alice.cookie).header("X-CSRF-TOKEN", alice.csrf)
                    .contentType("application/json").content("{\"version\":0,\"changes\":[]}")).andExpect(status().isNotFound());
        }
        assertFalse(qa.health().path("runActive").asBoolean());
    }

    @Test void reportAccessIsRecheckedAfterAnAdminHasPopulatedTheSharedReportCache() throws Exception {
        Session admin = login("admin"), alice = login(ALICE);
        var reports = read("/api/reports", admin);
        for (var report : reports) {
            String prefix = "/api/reports/" + report.path("id").asText();
            boolean owned = report.path("startedBy").asText().equals(ALICE);
            mvc.perform(get(prefix + "/preview").session(alice.cookie)).andExpect(owned ? status().isOk() : status().isNotFound());
            mvc.perform(get(prefix + "/download").session(alice.cookie)).andExpect(owned ? status().isOk() : status().isNotFound());
            if (!owned) {
                mvc.perform(get(prefix + "/download?format=json").session(alice.cookie)).andExpect(status().isNotFound());
                mvc.perform(get(prefix + "/affected-ids?row=0").session(alice.cookie)).andExpect(status().isNotFound());
                mvc.perform(put(prefix + "/findings/0/ignore").session(alice.cookie).header("X-CSRF-TOKEN", alice.csrf)
                        .contentType("application/json").content("{\"ignored\":true,\"sourceVersion\":\"invalid\"}")).andExpect(status().isNotFound());
            }
        }
    }

    @Test void privateListingPreviewsCannotBeReadDeletedOrSubmittedByAnotherQaUser() throws Exception {
        Session alice = login(ALICE), bob = login(BOB), admin = login("admin");
        var upload = new MockMultipartFile("file", "private.json", "application/json", "[{\"ID\":\"one\",\"asset_type\":\"Artwork\"}]".getBytes());
        var response = mvc.perform(multipart("/api/listings/preview").file(upload).param("mode", "input")
                .session(alice.cookie).header("X-CSRF-TOKEN", alice.csrf)).andExpect(status().isOk()).andReturn();
        String id = json.readTree(response.getResponse().getContentAsString()).path("previewId").asText();
        read("/api/listings/preview/" + id, alice); read("/api/listings/preview/" + id, admin);
        mvc.perform(get("/api/listings/preview/" + id).session(bob.cookie)).andExpect(status().isNotFound());
        mvc.perform(delete("/api/listings/preview/" + id).session(bob.cookie).header("X-CSRF-TOKEN", bob.csrf)).andExpect(status().isNotFound());
        mvc.perform(multipart("/api/runs").param("mode", "input").param("previewId", id).param("selectedRows", "[1]")
                .session(bob.cookie).header("X-CSRF-TOKEN", bob.csrf)).andExpect(status().isNotFound());
        read("/api/listings/preview/" + id, alice);
        mvc.perform(delete("/api/listings/preview/" + id).session(alice.cookie).header("X-CSRF-TOKEN", alice.csrf)).andExpect(status().isNoContent());
    }

    @Test void newRunOwnerComesFromTheSessionAndAdminRerunsRemainAttributedToTheAdmin() throws Exception {
        Session alice = login(ALICE), bob = login(BOB), admin = login("admin");
        var upload = new MockMultipartFile("file", "own.json", "application/json", "[]".getBytes());
        var response = mvc.perform(multipart("/api/runs").file(upload).param("mode", "input").param("startedBy", BOB)
                .session(alice.cookie).header("X-CSRF-TOKEN", alice.csrf)).andExpect(status().isAccepted()).andExpect(jsonPath("$.startedBy").value(ALICE)).andReturn();
        String id = json.readTree(response.getResponse().getContentAsString()).path("id").asText();
        mvc.perform(get("/api/runs/" + id).session(bob.cookie)).andExpect(status().isNotFound());
        awaitIdle();
        response = mvc.perform(post("/api/runs/RUN-ALICE/restart").session(admin.cookie).header("X-CSRF-TOKEN", admin.csrf))
                .andExpect(status().isAccepted()).andExpect(jsonPath("$.startedBy").value("admin")).andReturn();
        id = json.readTree(response.getResponse().getContentAsString()).path("id").asText();
        mvc.perform(get("/api/runs/" + id).session(alice.cookie)).andExpect(status().isNotFound());
        read("/api/runs/RUN-ALICE", alice);
        awaitIdle();
    }

    private void awaitIdle() throws Exception {
        for (int i = 0; i < 300 && qa.health().path("runActive").asBoolean(); i++) Thread.sleep(100);
        assertFalse(qa.health().path("runActive").asBoolean());
    }

    @Test void demotingAnAdministratorRestrictsTheirExistingSessionAndCachedReportLinksImmediately() throws Exception {
        String name = "temporary-admin@example.test";
        users.create(json.createObjectNode().put("username", name).put("password", PASSWORD).put("role", "ADMIN"), "admin");
        Session operator = login(name);
        var reports = read("/api/reports", operator);
        assertTrue(ids(read("/api/runs", operator), "id").containsAll(FIXTURES));
        users.update(name, json.createObjectNode().put("role", "QA").put("enabled", true), "admin");
        assertTrue(read("/api/runs", operator).isEmpty());
        assertTrue(read("/api/reports", operator).isEmpty());
        mvc.perform(get("/api/runs/RUN-ALICE").session(operator.cookie)).andExpect(status().isNotFound());
        for (var report : reports)
            mvc.perform(get("/api/reports/" + report.path("id").asText() + "/download").session(operator.cookie)).andExpect(status().isNotFound());
    }

    @Test void publicHealthKeepsTheGlobalBusyFlagWithoutLeakingAnotherUsersActiveRunId() throws Exception {
        Session alice = login(ALICE), bob = login(BOB), admin = login("admin");
        var target = org.springframework.test.util.AopTestUtils.getTargetObject(qa);
        var field = QaService.class.getDeclaredField("activeId"); field.setAccessible(true);
        Object previous = field.get(target);
        field.set(target, "RUN-ALICE");
        try {
            mvc.perform(get("/api/health")).andExpect(status().isOk())
                    .andExpect(jsonPath("$.runActive").value(true)).andExpect(jsonPath("$.activeRun").isEmpty());
            assertEquals("RUN-ALICE", read("/api/health", alice).path("activeRun").asText());
            assertTrue(read("/api/health", bob).path("activeRun").isNull());
            assertEquals("RUN-ALICE", read("/api/health", admin).path("activeRun").asText());
        } finally { field.set(target, previous); }
    }
}

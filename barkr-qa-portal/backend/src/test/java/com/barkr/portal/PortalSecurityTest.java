package com.barkr.portal;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@SpringBootTest(properties = {"debug=false", "logging.level.root=WARN"})
@AutoConfigureMockMvc
class PortalSecurityTest {
    static final Path temporary;
    static { try { temporary = Files.createTempDirectory("portal-security-test-"); } catch (Exception e) { throw new ExceptionInInitializerError(e); } }
    static final String password = "Test-only-password-982!";
    @DynamicPropertySource static void properties(DynamicPropertyRegistry properties) {
        properties.add("portal.runtime-dir", () -> temporary.resolve("runtime").toString());
        properties.add("portal.project-dir", () -> temporary.resolve("project").toString());
        properties.add("portal.bridge", () -> temporary.resolve("bridge/qa_bridge.py").toString());
    }
    @Autowired MockMvc mvc;
    @Autowired PortalUsers users;
    @Autowired QaService qa;
    @Autowired ObjectMapper json;
    record Session(MockHttpSession cookie, String csrf) {}

    @BeforeEach void accounts() throws Exception {
        if (users.setupRequired()) {
            users.setup(json.createObjectNode().put("setupToken", Files.readString(temporary.resolve("runtime/auth/setup-token.txt")))
                    .put("username", "admin").put("password", password));
            users.create(json.createObjectNode().put("username", "reviewer").put("password", password).put("role", "QA"), "admin");
        }
    }
    Session session(MockHttpSession cookie) throws Exception {
        var request = get("/api/auth/session"); if (cookie != null) request.session(cookie);
        var result = mvc.perform(request).andExpect(status().isOk()).andReturn();
        return new Session((MockHttpSession) result.getRequest().getSession(), json.readTree(result.getResponse().getContentAsString()).path("csrfToken").asText());
    }
    Session login(String username) throws Exception {
        Session anonymous = session(null); String oldId = anonymous.cookie.getId();
        var result = mvc.perform(post("/api/auth/login").session(anonymous.cookie).header("X-CSRF-TOKEN", anonymous.csrf)
                .param("username", username).param("password", password)).andExpect(status().isOk()).andReturn();
        MockHttpSession cookie = (MockHttpSession) result.getRequest().getSession();
        assertNotEquals(oldId, cookie.getId(), "login rotates the session ID"); return session(cookie);
    }
    @Test void anonymousRequestsAndWritesWithoutCsrfAreBlocked() throws Exception {
        mvc.perform(get("/api/runs")).andExpect(status().isUnauthorized()).andExpect(header().string("X-Request-ID", org.hamcrest.Matchers.matchesPattern("REQ-[0-9a-f-]{36}")));
        Session user = login("reviewer");
        mvc.perform(multipart("/api/runs").session(user.cookie).param("mode", "input")).andExpect(status().isForbidden());
        mvc.perform(get("/api/auth/session").session(user.cookie)).andExpect(jsonPath("$.user.role").value("QA"))
                .andExpect(jsonPath("$.user.passwordHash").doesNotExist());
    }
    @Test void qaCanUseReadChecksButCannotSubmitEitherWriteModeOrManageAccountsAndSettings() throws Exception {
        Session reviewer = login("reviewer");
        for (String mode : new String[]{"load", "check"}) {
            mvc.perform(multipart("/api/runs").session(reviewer.cookie).header("X-CSRF-TOKEN", reviewer.csrf).param("mode", mode).param("limit", "0"))
                    .andExpect(status().isForbidden());
        }
        // These requests reach normal validation, but intentionally cannot start a pipeline.
        for (String mode : new String[]{"input", "database"}) {
            mvc.perform(multipart("/api/runs").session(reviewer.cookie).header("X-CSRF-TOKEN", reviewer.csrf).param("mode", mode).param("limit", "0"))
                    .andExpect(status().isBadRequest());
        }
        mvc.perform(get("/api/auth/users").session(reviewer.cookie)).andExpect(status().isForbidden());
        mvc.perform(get("/api/configuration/database").session(reviewer.cookie)).andExpect(status().isForbidden());
        mvc.perform(put("/api/configuration/mappings/card.json").session(reviewer.cookie).header("X-CSRF-TOKEN", reviewer.csrf))
                .andExpect(status().isForbidden());
        mvc.perform(get("/api/runs").session(reviewer.cookie)).andExpect(status().isOk());
        assertTrue(qa.health().path("activeRun").isNull());
    }
    @Test void adminsCanCreateUsersAndReachBothWriteModesWithoutExecutingThem() throws Exception {
        Session admin = login("admin");
        String name = "qa-" + UUID.randomUUID();
        mvc.perform(post("/api/auth/users").session(admin.cookie).header("X-CSRF-TOKEN", admin.csrf).contentType("application/json")
                .content(json.createObjectNode().put("username", name).put("password", password).put("role", "QA").toString()))
                .andExpect(status().isOk()).andExpect(jsonPath("$.role").value("QA")).andExpect(jsonPath("$.passwordHash").doesNotExist());
        for (String mode : new String[]{"load", "check"}) {
            mvc.perform(multipart("/api/runs").session(admin.cookie).header("X-CSRF-TOKEN", admin.csrf).param("mode", mode).param("limit", "0"))
                    .andExpect(status().isBadRequest());
        }
        String saved = Files.readString(temporary.resolve("runtime/auth/users.json"));
        assertFalse(saved.contains(password)); assertTrue(saved.contains("$2a$12$"));
        mvc.perform(put("/api/auth/users/admin").session(admin.cookie).header("X-CSRF-TOKEN", admin.csrf).contentType("application/json")
                .content("{\"role\":\"QA\",\"enabled\":true}")).andExpect(status().isConflict());
    }
    @Test void rerunsCheckTheStoredModeAndCannotBypassWriteAuthorization() throws Exception {
        String id = "RUN-REPLAY-TEST";
        Path directory = temporary.resolve("runtime").resolve(id); Files.createDirectories(directory);
        // Add only a harmless state fixture; no input is provided, so even an allowed replay cannot execute.
        var state = json.createObjectNode().put("id", id).put("mode", "check").put("status", "FAILED").put("asset", "card").put("startedBy", "reviewer");
        // The service loads persisted states at startup, so use its own map for this isolated fixture.
        var field = QaService.class.getDeclaredField("runs"); field.setAccessible(true);
        @SuppressWarnings("unchecked") var runs = (java.util.Map<String, com.fasterxml.jackson.databind.node.ObjectNode>) field.get(org.springframework.test.util.AopTestUtils.getTargetObject(qa));
        runs.put(id, state);
        Session reviewer = login("reviewer");
        mvc.perform(post("/api/runs/" + id + "/rerun").session(reviewer.cookie).header("X-CSRF-TOKEN", reviewer.csrf)
                .contentType("application/json").content("{\"version\":0}")).andExpect(status().isForbidden());
        assertTrue(qa.health().path("activeRun").isNull());
        runs.remove(id);
    }
    @Test void rerunFromStartAndResumeCheckTheStoredModeBeforeAnyRule() throws Exception {
        String id = "RUN-RESUME-TEST";
        var state = json.createObjectNode().put("id", id).put("mode", "check").put("status", "FAILED").put("asset", "card").put("startedBy", "reviewer");
        var field = QaService.class.getDeclaredField("runs"); field.setAccessible(true);
        @SuppressWarnings("unchecked") var runs = (java.util.Map<String, com.fasterxml.jackson.databind.node.ObjectNode>) field.get(org.springframework.test.util.AopTestUtils.getTargetObject(qa));
        runs.put(id, state);
        try {
            Session reviewer = login("reviewer");
            for (String action : java.util.List.of("restart", "resume"))
                mvc.perform(post("/api/runs/" + id + "/" + action).session(reviewer.cookie).header("X-CSRF-TOKEN", reviewer.csrf)).andExpect(status().isForbidden());
            // An administrator passes authorization; this run finished with findings, so there is nothing to resume.
            Session admin = login("admin");
            mvc.perform(post("/api/runs/" + id + "/resume").session(admin.cookie).header("X-CSRF-TOKEN", admin.csrf)).andExpect(status().isConflict());
            assertTrue(qa.health().path("activeRun").isNull());
        } finally { runs.remove(id); }
    }
    @Test void roleRevocationAndDisablingApplyToAlreadySignedInSessionsAndLogoutEndsAccess() throws Exception {
        String name = "operator-" + UUID.randomUUID();
        users.create(json.createObjectNode().put("username", name).put("password", password).put("role", "ADMIN"), "admin");
        Session operator = login(name);
        mvc.perform(get("/api/auth/users").session(operator.cookie)).andExpect(status().isOk());
        users.update(name, json.createObjectNode().put("role", "QA").put("enabled", true), "admin");
        mvc.perform(get("/api/auth/users").session(operator.cookie)).andExpect(status().isForbidden());
        mvc.perform(multipart("/api/runs").session(operator.cookie).header("X-CSRF-TOKEN", operator.csrf).param("mode", "load"))
                .andExpect(status().isForbidden());
        users.update(name, json.createObjectNode().put("role", "QA").put("enabled", false), "admin");
        mvc.perform(get("/api/runs").session(operator.cookie)).andExpect(status().isUnauthorized());
        Session reviewer = login("reviewer");
        mvc.perform(post("/api/auth/logout").session(reviewer.cookie).header("X-CSRF-TOKEN", reviewer.csrf)).andExpect(status().isOk());
        assertTrue(reviewer.cookie.isInvalid());
        mvc.perform(get("/api/runs")).andExpect(status().isUnauthorized());
    }
    @Test void everySignedInRoleCanReadTheDatabaseStatusButAnonymousCannot() throws Exception {
        mvc.perform(get("/api/database/status")).andExpect(status().isUnauthorized());
        // QA users run Database QA too. This test bridge does not exist, so the check reports itself unavailable.
        for (String name : java.util.List.of("reviewer", "admin")) {
            Session session = login(name);
            String body = mvc.perform(get("/api/database/status").session(session.cookie)).andExpect(status().isOk())
                    .andExpect(jsonPath("$.reachable").value(false)).andExpect(jsonPath("$.reason").value("unavailable"))
                    .andExpect(jsonPath("$.host").doesNotExist()).andExpect(jsonPath("$.user").doesNotExist()).andExpect(jsonPath("$.password").doesNotExist())
                    .andReturn().getResponse().getContentAsString();
            assertFalse(body.contains(password));
        }
        assertTrue(qa.health().path("activeRun").isNull());
        assertFalse(qa.health().has("database"), "health stays minimal");
    }
    @Test void failedLoginsAreThrottledAndSetupCannotBeClaimedAgain() throws Exception {
        Session anonymous = session(null);
        for (int i = 0; i < 5; i++) mvc.perform(post("/api/auth/login").session(anonymous.cookie).header("X-CSRF-TOKEN", anonymous.csrf)
                .param("username", "unknown").param("password", "wrong")).andExpect(status().isUnauthorized());
        mvc.perform(post("/api/auth/login").session(anonymous.cookie).header("X-CSRF-TOKEN", anonymous.csrf)
                .param("username", "unknown").param("password", "wrong")).andExpect(status().isTooManyRequests());
        mvc.perform(post("/api/auth/setup").session(anonymous.cookie).header("X-CSRF-TOKEN", anonymous.csrf).contentType("application/json")
                .content("{}")).andExpect(status().isConflict());
    }
}

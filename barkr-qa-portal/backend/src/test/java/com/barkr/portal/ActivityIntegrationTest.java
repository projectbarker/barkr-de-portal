package com.barkr.portal;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.*;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import java.nio.file.*;
import java.util.UUID;
import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@SpringBootTest(properties = {"debug=false", "logging.level.root=WARN"})
@AutoConfigureMockMvc
class ActivityIntegrationTest {
    static final Path temporary;
    static final String PASSWORD = "Activity-test-password-489!";
    static {
        try {
            temporary = Files.createTempDirectory("portal-activity-test-");
            Files.createDirectories(temporary.resolve("engine"));
            Files.writeString(temporary.resolve("engine/main.py"), "# fixture");
            Files.writeString(temporary.resolve("bridge.py"), "import time\ntime.sleep(2)\n");
            Files.writeString(temporary.resolve("review_tools.py"), """
                import sys,json
                from pathlib import Path
                args=sys.argv
                def value(flag): return args[args.index(flag)+1]
                source=json.loads(Path(value('--source')).read_text())
                changes=json.loads(Path(value('--corrections')).read_text())['changes']
                source[0]['title']=changes[0]['value']
                Path(value('--output')).write_text(json.dumps(source))
                """);
            for (String id : new String[]{"RUN-SEED", "RUN-CORRECTION"}) {
                Path dir = temporary.resolve("runtime").resolve(id);
                Files.createDirectories(dir.resolve("input")); Files.createDirectories(dir.resolve("artifacts"));
                String stages = "[{\"id\":\"validation\",\"status\":\"PASSED\"},{\"id\":\"sot\",\"status\":\"PASSED\"},{\"id\":\"qa\",\"status\":\"FAILED\"},{\"id\":\"reports\",\"status\":\"PASSED\"}]";
                Files.writeString(dir.resolve("run.json"), "{\"id\":\"" + id + "\",\"filename\":\"artwork.json\",\"mode\":\"input\",\"asset\":\"artwork\",\"status\":\"FAILED\",\"startedBy\":\"reviewer\",\"startedAt\":\"2026-12-23T15:00:00Z\",\"stages\":" + stages + ",\"logs\":[]}");
                Files.writeString(dir.resolve("input/artwork.json"), "[{\"ID\":\"one\",\"title\":\"original\",\"asset_type\":\"Artwork\"}]");
                if (id.equals("RUN-SEED")) {
                    var seed = (com.fasterxml.jackson.databind.node.ObjectNode) new ObjectMapper().readTree(dir.resolve("run.json").toFile());
                    seed.put("mode", "check");
                    seed.withArray("stages").insertObject(2).put("id", "push").put("status", "PASSED");
                    Files.writeString(dir.resolve("run.json"), seed.toString());
                    Files.writeString(dir.resolve("artifacts/sot_gate.json"), "{}");
                    Files.writeString(dir.resolve("artifacts/sot_report_original_issues.json"), "[{\"problematic_key\":\"title\",\"issue\":\"Missing title\",\"affected_ids\":[\"one\"]}]");
                } else {
                    Files.createDirectories(dir.resolve("review"));
                    Files.writeString(dir.resolve("review/index.json"), "{\"formatVersion\":2,\"rows\":[{\"id\":\"field-1\",\"recordId\":\"one\",\"field\":\"title\",\"editable\":true,\"originalValue\":\"original\"}],\"records\":[]}");
                }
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
    record Session(MockHttpSession cookie, String csrf) {}
    @BeforeEach void accounts() throws Exception {
        if (users.setupRequired()) {
            users.setup(json.createObjectNode().put("setupToken", Files.readString(temporary.resolve("runtime/auth/setup-token.txt"))).put("username", "admin").put("password", PASSWORD));
            users.create(json.createObjectNode().put("username", "reviewer").put("password", PASSWORD).put("role", "QA"), "admin");
        }
    }
    Session session(MockHttpSession cookie) throws Exception {
        var request = get("/api/auth/session"); if (cookie != null) request.session(cookie);
        var result = mvc.perform(request).andExpect(status().isOk()).andReturn();
        return new Session((MockHttpSession) result.getRequest().getSession(), json.readTree(result.getResponse().getContentAsString()).path("csrfToken").asText());
    }
    Session login(String name) throws Exception {
        var anonymous = session(null);
        var result = mvc.perform(post("/api/auth/login").session(anonymous.cookie).header("X-CSRF-TOKEN", anonymous.csrf).param("username", name).param("password", PASSWORD)).andExpect(status().isOk()).andReturn();
        return session((MockHttpSession) result.getRequest().getSession());
    }
    JsonNode read(String path, Session session) throws Exception {
        return json.readTree(mvc.perform(get(path).session(session.cookie)).andExpect(status().isOk()).andReturn().getResponse().getContentAsString());
    }
    JsonNode event(Session admin, String action, String runId) throws Exception {
        var rows = read("/api/activity?action=" + action + "&runId=" + runId + "&pageSize=100", admin).path("rows");
        assertFalse(rows.isEmpty(), action + " must be recorded"); return rows.get(0);
    }
    void idle() throws Exception {
        for (int i = 0; i < 300 && qa.health().path("runActive").asBoolean(); i++) Thread.sleep(50);
        assertFalse(qa.health().path("runActive").asBoolean());
    }

    @Test void onlyAdministratorsCanReadTheActivityApiAndReadingDoesNotCreateEvents() throws Exception {
        Session admin = login("admin"), reviewer = login("reviewer");
        mvc.perform(get("/api/activity")).andExpect(status().isUnauthorized());
        mvc.perform(get("/api/activity").session(reviewer.cookie)).andExpect(status().isForbidden());
        var before = read("/api/activity", admin);
        assertTrue(before.path("actions").size() >= 10);
        assertEquals(before.path("total"), read("/api/activity", admin).path("total"));
        mvc.perform(get("/api/activity?pageSize=101").session(admin.cookie)).andExpect(status().isBadRequest());
        mvc.perform(multipart("/api/runs").param("mode", "load").session(reviewer.cookie).header("X-CSRF-TOKEN", reviewer.csrf)).andExpect(status().isForbidden());
        var denied = read("/api/activity?user=reviewer&action=RUN_STARTED", admin).path("rows").get(0);
        assertEquals("DENIED", denied.path("outcome").asText()); assertEquals(403, denied.path("status").asInt());
    }

    @Test void accountChangesRecordTheActorAndBeforeAfterAccessWithoutPasswords() throws Exception {
        Session admin = login("admin"), reviewer = login("reviewer");
        String name = "new-" + UUID.randomUUID().toString().substring(0, 8);
        var body = json.createObjectNode().put("username", name).put("password", PASSWORD).put("role", "QA");
        mvc.perform(post("/api/auth/users").session(admin.cookie).header("X-CSRF-TOKEN", admin.csrf).contentType("application/json").content(body.toString())).andExpect(status().isOk());
        mvc.perform(put("/api/auth/users/" + name).session(admin.cookie).header("X-CSRF-TOKEN", admin.csrf).contentType("application/json").content("{\"role\":\"ADMIN\",\"enabled\":false}")).andExpect(status().isOk());
        var changed = event(admin, "USER_UPDATED", "");
        assertEquals("admin", changed.path("user").asText()); assertEquals("ADMIN", changed.path("role").asText());
        assertEquals(name, changed.path("details").path("targetUser").asText());
        assertEquals("QA", changed.path("details").path("previousRole").asText());
        assertEquals("ADMIN", changed.path("details").path("role").asText());
        assertTrue(changed.path("details").path("previousEnabled").asBoolean()); assertFalse(changed.path("details").path("enabled").asBoolean());
        mvc.perform(post("/api/auth/users").session(reviewer.cookie).header("X-CSRF-TOKEN", reviewer.csrf).contentType("application/json").content(body.toString())).andExpect(status().isForbidden());
        var denied = read("/api/activity?user=reviewer&action=USER_CREATED", admin).path("rows").get(0);
        assertEquals("DENIED", denied.path("outcome").asText()); assertEquals("QA", denied.path("role").asText());
        try (var files = Files.walk(temporary.resolve("runtime/activity"))) {
            for (Path file : files.filter(p -> p.toString().endsWith(".json")).toList()) {
                String saved = Files.readString(file); assertFalse(saved.contains(PASSWORD)); assertFalse(saved.contains("passwordHash")); assertFalse(saved.contains("csrfToken"));
            }
        }
    }

    @Test void pipelineActionsRecordThePersonActingAndRerunsLinkBackToTheirParent() throws Exception {
        Session admin = login("admin"), reviewer = login("reviewer");
        var file = new MockMultipartFile("file", "activity.json", "application/json", "[]".getBytes());
        var response = mvc.perform(multipart("/api/runs").file(file).param("mode", "input").session(reviewer.cookie).header("X-CSRF-TOKEN", reviewer.csrf)).andExpect(status().isAccepted()).andReturn();
        String id = json.readTree(response.getResponse().getContentAsString()).path("id").asText();
        mvc.perform(post("/api/runs/" + id + "/cancel").session(admin.cookie).header("X-CSRF-TOKEN", admin.csrf)).andExpect(status().isOk()); idle();
        assertEquals("reviewer", event(admin, "RUN_STARTED", id).path("user").asText());
        assertEquals("admin", event(admin, "RUN_CANCELLED", id).path("user").asText());
        response = mvc.perform(post("/api/runs/" + id + "/restart").session(reviewer.cookie).header("X-CSRF-TOKEN", reviewer.csrf)).andExpect(status().isAccepted()).andReturn();
        String child = json.readTree(response.getResponse().getContentAsString()).path("id").asText();
        mvc.perform(post("/api/runs/" + child + "/cancel").session(admin.cookie).header("X-CSRF-TOKEN", admin.csrf)).andExpect(status().isOk()); idle();
        var rerun = event(admin, "RUN_RERUN", child);
        assertEquals(id, rerun.path("details").path("parentRunId").asText()); assertEquals("reviewer", rerun.path("user").asText());
        mvc.perform(post("/api/runs/RUN-SEED/resume").session(admin.cookie).header("X-CSRF-TOKEN", admin.csrf)).andExpect(status().isAccepted());
        mvc.perform(post("/api/runs/RUN-SEED/cancel").session(admin.cookie).header("X-CSRF-TOKEN", admin.csrf)).andExpect(status().isOk()); idle();
        var resumed = event(admin, "RUN_RESUMED", "RUN-SEED");
        assertEquals("admin", resumed.path("user").asText()); assertEquals("qa", resumed.path("details").path("stage").asText());
    }

    @Test void ignoreRestoreAndSavedCorrectionsProduceCompactRunLinkedEvents() throws Exception {
        Session admin = login("admin"), reviewer = login("reviewer");
        String reportId = "";
        for (var report : read("/api/reports", reviewer)) if (report.path("runId").asText().equals("RUN-SEED") && report.path("type").asText().equals("QA JSON report")) reportId = report.path("id").asText();
        assertFalse(reportId.isEmpty());
        String version = read("/api/reports/" + reportId + "/preview", reviewer).path("sourceVersion").asText();
        for (boolean ignored : new boolean[]{true, false}) {
            var body = json.createObjectNode().put("sourceVersion", version).put("ignored", ignored);
            mvc.perform(put("/api/reports/" + reportId + "/findings/0/ignore").session(reviewer.cookie).header("X-CSRF-TOKEN", reviewer.csrf).contentType("application/json").content(body.toString())).andExpect(status().isOk());
            var event = event(admin, ignored ? "FINDINGS_IGNORED" : "FINDINGS_RESTORED", "RUN-SEED");
            assertEquals("title", event.path("details").path("column").asText()); assertEquals("reviewer", event.path("user").asText());
        }
        String original = Files.readString(temporary.resolve("runtime/RUN-CORRECTION/input/artwork.json"));
        mvc.perform(put("/api/runs/RUN-CORRECTION/corrections").session(reviewer.cookie).header("X-CSRF-TOKEN", reviewer.csrf).contentType("application/json")
                .content("{\"version\":0,\"changes\":[{\"id\":\"field-1\",\"value\":\"private-correction-value\"}]}")).andExpect(status().isOk());
        var saved = event(admin, "CORRECTIONS_SAVED", "RUN-CORRECTION");
        assertEquals(1, saved.path("details").path("revision").asInt()); assertEquals(1, saved.path("details").path("savedFields").asInt());
        assertFalse(saved.toString().contains("private-correction-value"));
        assertEquals(original, Files.readString(temporary.resolve("runtime/RUN-CORRECTION/input/artwork.json")));
    }
}

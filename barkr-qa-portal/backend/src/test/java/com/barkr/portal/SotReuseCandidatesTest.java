package com.barkr.portal;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.MessageDigest;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;

class SotReuseCandidatesTest {
    @TempDir Path root;
    final ObjectMapper json = new ObjectMapper();

    void prior(String id, String owner, String status, String mode, String sha, boolean reusable) throws Exception {
        Path directory = root.resolve("runtime").resolve(id); Files.createDirectories(directory);
        var run = json.createObjectNode().put("id", id).put("startedBy", owner).put("filename", "watch.json")
            .put("mode", mode).put("asset", "watch").put("status", status).put("fileSha256", sha)
            .put("sotReusable", reusable).put("startedAt", "2026-12-24T10:00:00Z");
        run.putArray("stages"); run.putArray("logs"); run.putObject("counts");
        json.writeValue(directory.resolve("run.json").toFile(), run);
    }

    @Test void onlyCompletedMatchingRunsWithTheExactSameOwnerAreOfferedToTheWorker() throws Exception {
        byte[] source = "[]".getBytes(StandardCharsets.UTF_8);
        String sha = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(source));
        prior("RUN-11111111", "qa@example.test", "FAILED", "input", sha, true);
        prior("RUN-22222222", "other@example.test", "PASSED", "input", sha, true);
        prior("RUN-33333333", "qa@example.test", "PASSED", "input", "different", true);
        prior("RUN-44444444", "qa@example.test", "CANCELLED", "input", sha, true);
        prior("RUN-55555555", "qa@example.test", "PASSED", "check", sha, true);
        prior("RUN-66666666", "qa@example.test", "PASSED", "input", sha, false);
        Path project = root.resolve("engine"); Files.createDirectories(project); Files.writeString(project.resolve("main.py"), "# fixture");
        Path bridge = root.resolve("bridge.py");
        Files.writeString(bridge, "import json,sys\nprint(' '.join(sys.argv),flush=True)\nprint(json.dumps({'type':'result','status':'PASSED','counts':{'records':0}}),flush=True)\n");
        Path python = Path.of("../.venv/Scripts/python.exe").toAbsolutePath().normalize();
        if (!Files.isRegularFile(python)) python = Path.of("../.venv/bin/python").toAbsolutePath().normalize();
        var previous = SecurityContextHolder.getContext();
        var qa = new QaService(json, project.toString(), root.resolve("runtime").toString(), bridge.toString(), python.toString(), 30, 1024);
        try {
            var context = SecurityContextHolder.createEmptyContext();
            // Even an admin's cache does not use another user's artifacts.
            context.setAuthentication(UsernamePasswordAuthenticationToken.authenticated("qa@example.test", null, List.of(new SimpleGrantedAuthority("ROLE_ADMIN"))));
            SecurityContextHolder.setContext(context);
            String id = qa.create("input", "watch", null, new MockMultipartFile("file", "watch.json", "application/json", source), null, false).path("id").asText();
            for (int i = 0; i < 200 && qa.health().path("runActive").asBoolean(); i++) Thread.sleep(50);
            var candidates = json.readTree(root.resolve("runtime").resolve(id).resolve("sot_reuse_candidates.json").toFile());
            assertEquals("qa@example.test", candidates.path("owner").asText());
            assertEquals(1, candidates.path("runs").size()); assertEquals("RUN-11111111", candidates.path("runs").get(0).asText());
            assertTrue(qa.getRun(id).path("logs").toString().contains("--sot-reuse-candidates"));
            assertEquals("PASSED", qa.getRun(id).path("status").asText());
        } finally { SecurityContextHolder.setContext(previous); qa.close(); }
    }

    @Test void realOwnedRunsReuseCompletedSotFailuresWithoutStartingLaterStages() throws Exception {
        Path portal = Path.of("..").toAbsolutePath().normalize();
        Path python = portal.resolve(".venv/Scripts/python.exe");
        if (!Files.isRegularFile(python)) python = portal.resolve(".venv/bin/python");
        var payload = json.readTree(portal.resolve("../sot_checker/examples/watch_valid.json").normalize().toFile());
        ((com.fasterxml.jackson.databind.node.ObjectNode) payload.get(0)).put("ID", "invalid-cache-fixture");
        byte[] input = json.writeValueAsBytes(payload);
        var qa = new QaService(json, portal.resolve("../barkr-database-qa").normalize().toString(), root.resolve("runtime").toString(),
                portal.resolve("bridge/qa_bridge.py").toString(), python.toString(), 60, 1024);
        var previous = SecurityContextHolder.getContext();
        try {
            var context = SecurityContextHolder.createEmptyContext();
            context.setAuthentication(UsernamePasswordAuthenticationToken.authenticated("qa@example.test", null, List.of(new SimpleGrantedAuthority("ROLE_QA"))));
            SecurityContextHolder.setContext(context);
            String first = qa.create("input", "watch", null, new MockMultipartFile("file", "watch.json", "application/json", input), 1, false).path("id").asText();
            idle(qa);
            assertEquals("FAILED", qa.getRun(first).path("status").asText());
            assertTrue(qa.getRun(first).path("sotReusable").asBoolean());
            String second = qa.create("input", "watch", null, new MockMultipartFile("file", "watch.json", "application/json", input), 1, false).path("id").asText();
            idle(qa);
            var reused = qa.getRun(second);
            assertEquals("FAILED", reused.path("status").asText());
            assertEquals(qa.getRun(first).path("counts"), reused.path("counts"));
            assertTrue(reused.path("sotReusable").asBoolean());
            boolean cached = false;
            for (var stage : reused.path("stages")) {
                if (stage.path("id").asText().equals("sot")) cached = stage.path("message").asText().contains("Reused matching SOT");
                if (stage.path("id").asText().equals("qa")) assertEquals("SKIPPED", stage.path("status").asText());
            }
            assertTrue(cached);
            assertEquals(Files.readString(root.resolve("runtime").resolve(first).resolve("artifacts/sot_report_original_issues.json")),
                    Files.readString(root.resolve("runtime").resolve(second).resolve("artifacts/sot_report_original_issues.json")));
            assertFalse(Files.exists(root.resolve("runtime").resolve(second).resolve("push_input")));
        } finally { SecurityContextHolder.setContext(previous); qa.close(); }
    }

    private void idle(QaService qa) throws Exception {
        for (int i = 0; i < 300 && qa.health().path("runActive").asBoolean(); i++) Thread.sleep(50);
        assertFalse(qa.health().path("runActive").asBoolean(), "Fixture worker did not finish");
    }

    @Test void optionalCacheMetadataFailureDoesNotStopTheValidationWorker() throws Exception {
        Path project = root.resolve("engine"); Files.createDirectories(project); Files.writeString(project.resolve("main.py"), "# fixture");
        Path bridge = root.resolve("bridge.py");
        Files.writeString(bridge, "import json\nprint(json.dumps({'type':'result','status':'PASSED','counts':{'records':0}}),flush=True)\n");
        Path python = Path.of("../.venv/Scripts/python.exe").toAbsolutePath().normalize();
        if (!Files.isRegularFile(python)) python = Path.of("../.venv/bin/python").toAbsolutePath().normalize();
        var qa = org.mockito.Mockito.spy(new QaService(json, project.toString(), root.resolve("runtime").toString(), bridge.toString(), python.toString(), 30, 1024));
        org.mockito.Mockito.doThrow(new java.io.IOException("fixture cache unavailable")).when(qa).writeSotReuseCandidates(org.mockito.ArgumentMatchers.any());
        var previous = SecurityContextHolder.getContext();
        try {
            var context = SecurityContextHolder.createEmptyContext();
            context.setAuthentication(UsernamePasswordAuthenticationToken.authenticated("qa@example.test", null, List.of(new SimpleGrantedAuthority("ROLE_QA"))));
            SecurityContextHolder.setContext(context);
            String id = qa.create("input", "watch", null, new MockMultipartFile("file", "watch.json", "application/json", "[]".getBytes(StandardCharsets.UTF_8)), null, false).path("id").asText();
            idle(qa);
            assertEquals("PASSED", qa.getRun(id).path("status").asText());
            assertTrue(qa.getRun(id).path("logs").toString().contains("starting fresh validation"));
            assertFalse(qa.getRun(id).path("sotReusable").asBoolean());
        } finally { SecurityContextHolder.setContext(previous); qa.close(); }
    }
}

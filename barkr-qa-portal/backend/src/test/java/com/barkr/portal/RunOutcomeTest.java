package com.barkr.portal;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HashMap;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

/** A failed run says whether its checks found problems or its execution stopped; the stored status is unchanged. */
class RunOutcomeTest {
    @TempDir Path temporary;
    private final ObjectMapper json = new ObjectMapper();

    @Test void eachStatusHasOneOutcome() {
        Map<String, String> expected = Map.of("PASSED", "passed", "WARNING", "warning", "CANCELLED", "cancelled", "QUEUED", "running", "RUNNING", "running");
        expected.forEach((status, outcome) -> assertEquals(outcome, QaService.outcome(json.createObjectNode().put("status", status)), status));
        assertEquals("findings", QaService.outcome(json.createObjectNode().put("status", "FAILED")), "checks finished and found problems");
        assertEquals("findings", QaService.outcome(json.createObjectNode().put("status", "FAILED").put("error", "  ")));
        assertEquals("stopped", QaService.outcome(json.createObjectNode().put("status", "FAILED").put("error", "Database connection is not ready.")));
        // Cancelling keeps its own outcome even when the stopped process left an error behind.
        assertEquals("cancelled", QaService.outcome(json.createObjectNode().put("status", "CANCELLED").put("error", "Execution stopped.")));
    }

    @Test void historyAndRunDetailsCarryTheOutcomeAndRerunStaysAvailable() throws Exception {
        write("RUN-FINDINGS", "FAILED", null);
        write("RUN-STOPPED", "FAILED", "The QA process ended without a result (exit 1). Check the execution log.");
        write("RUN-CANCELLED", "CANCELLED", null);
        write("RUN-PASSED", "PASSED", null);
        Path project = temporary.resolve("engine");
        Files.createDirectories(project);
        QaService qa = new QaService(json, project.toString(), temporary.resolve("runtime").toString(), temporary.resolve("bridge.py").toString(), "python", 30, 1024);
        try {
            Map<String, String> outcomes = new HashMap<>();
            for (JsonNode run : qa.listRuns()) outcomes.put(run.path("id").asText(), run.path("outcome").asText());
            assertEquals(Map.of("RUN-FINDINGS", "findings", "RUN-STOPPED", "stopped", "RUN-CANCELLED", "cancelled", "RUN-PASSED", "passed"), outcomes);
            JsonNode stopped = qa.runDetails("RUN-STOPPED");
            assertEquals("FAILED", stopped.path("status").asText(), "the stored status is unchanged");
            assertEquals("stopped", stopped.path("outcome").asText());
            // No SOT checkpoint: the run can only start again, and says so for the API.
            for (String id : new String[]{"RUN-FINDINGS", "RUN-STOPPED", "RUN-CANCELLED"}) {
                JsonNode resume = qa.runDetails(id).path("resume");
                assertTrue(resume.isObject(), id + " still offers Rerun from start");
                assertFalse(resume.path("available").asBoolean(), id);
            }
            assertFalse(qa.runDetails("RUN-PASSED").has("resume"));
        } finally { qa.close(); }
    }

    private void write(String id, String status, String error) throws Exception {
        Path dir = temporary.resolve("runtime").resolve(id);
        Files.createDirectories(dir);
        var run = json.createObjectNode().put("id", id).put("filename", "watch.json").put("mode", "check").put("asset", "watch")
                .put("status", status).put("startedAt", "2026-12-24T10:00:00Z");
        if (error != null) run.put("error", error);
        run.putArray("stages"); run.putArray("logs");
        Files.writeString(dir.resolve("run.json"), run.toString());
    }
}

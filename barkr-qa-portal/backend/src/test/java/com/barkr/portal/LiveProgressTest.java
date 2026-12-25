package com.barkr.portal;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.mock.web.MockMultipartFile;
import java.nio.file.*;
import static org.junit.jupiter.api.Assertions.*;

class LiveProgressTest {
    @TempDir Path root;
    final ObjectMapper json = new ObjectMapper();

    @Test void progressIsStageScopedDurableAndSeparateFromWorkerLiveness() throws Exception {
        Path project = root.resolve("engine"); Files.createDirectories(project);
        Files.writeString(project.resolve("main.py"), "# fixture engine");
        Path bridge = root.resolve("bridge.py");
        Files.writeString(bridge, "import json,time\nprint(json.dumps({'type':'stage','name':'sot','status':'RUNNING','message':'Checking'}),flush=True)\ntime.sleep(20)\n");
        Path python = Path.of("../.venv/Scripts/python.exe").toAbsolutePath().normalize();
        if (!Files.isRegularFile(python)) python = Path.of("../.venv/bin/python").toAbsolutePath().normalize();
        var qa = new QaService(json, project.toString(), root.resolve("runtime").toString(), bridge.toString(), python.toString(), 30, 1024);
        try {
            String id = qa.create("input", "watch", null, new MockMultipartFile("file", "fixture.json", "application/json", "[]".getBytes()), null, false).path("id").asText();
            for (int i = 0; i < 100 && !qa.getRun(id).path("progress").path("stage").asText().equals("sot"); i++) Thread.sleep(50);
            assertEquals("sot", qa.getRun(id).path("progress").path("stage").asText());
            var live = qa.runDetails(id).path("live");
            assertEquals("RUNNING", live.path("workerState").asText());
            assertFalse(live.path("checkedAt").asText().isBlank());
            assertFalse(qa.getRun(id).has("live"), "Liveness must be observed, not persisted as a stale heartbeat");
            qa.accept(id, "{\"type\":\"progress\",\"stage\":\"sot\",\"processed\":250}");
            var progress = qa.getRun(id).path("progress");
            assertEquals(250, progress.path("processed").asInt()); assertFalse(progress.has("total"));
            String updated = qa.getRun(id).path("lastProgressAt").asText();
            int logCount = qa.getRun(id).path("logs").size();
            qa.accept(id, "{\"type\":\"log\",\"message\":\"Still working\"}");
            assertEquals(updated, qa.getRun(id).path("lastProgressAt").asText(), "Output is not necessarily record progress");
            qa.accept(id, "{\"type\":\"progress\",\"stage\":\"sot\",\"processed\":250}");
            assertEquals(updated, qa.getRun(id).path("lastProgressAt").asText(), "Unchanged counters must not fake progress");
            assertEquals(logCount + 1, qa.getRun(id).path("logs").size(), "Progress events must not flood logs");
            qa.accept(id, "{\"type\":\"progress\",\"stage\":\"sot\",\"processed\":500,\"total\":501}");
            for (String invalid : new String[]{"{\"processed\":-1}", "{\"processed\":499}", "{\"processed\":502}", "{\"processed\":501,\"total\":500}", "{\"processed\":1.5}"})
                qa.accept(id, invalid.replace("{", "{\"type\":\"progress\",\"stage\":\"sot\","));
            assertEquals(500, qa.getRun(id).path("progress").path("processed").asInt());
            qa.accept(id, "{\"type\":\"stage\",\"name\":\"sot\",\"status\":\"PASSED\"}");
            qa.accept(id, "{\"type\":\"stage\",\"name\":\"qa\",\"status\":\"RUNNING\"}");
            assertEquals("qa", qa.getRun(id).path("progress").path("stage").asText());
            assertFalse(qa.getRun(id).path("progress").has("processed"), "SOT counts must not become database QA progress");
            qa.accept(id, "{\"type\":\"progress\",\"stage\":\"sot\",\"processed\":501,\"total\":501}");
            assertFalse(qa.getRun(id).path("progress").has("processed"), "Late events from a finished stage must be ignored");
            var saved = json.readTree(root.resolve("runtime").resolve(id).resolve("run.json").toFile());
            assertEquals("qa", saved.path("progress").path("stage").asText()); assertFalse(saved.has("live"));
            assertFalse(qa.visibleHealth().has("progress")); assertFalse(qa.visibleHealth().has("live"));
            qa.accept(id, "{\"type\":\"result\",\"status\":\"PASSED\",\"counts\":{\"records\":501}}");
            assertFalse(qa.runDetails(id).has("live"));
        } finally { qa.close(); }
    }
}

package com.barkr.portal;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.mock.web.MockMultipartFile;
import java.io.IOException;
import java.nio.file.*;
import java.util.*;
import java.util.stream.Stream;
import static org.junit.jupiter.api.Assertions.*;

class ShutdownTest {
    @TempDir Path root;
    final ObjectMapper json = new ObjectMapper();

    /** close() used to return while the run's worker was still recording the killed process as a failure, so the
     *  worker wrote to runtime/ after the service was gone (and raced the test's temp folder cleanup in CI). */
    @Test void closeWaitsForTheRunWorkerAndLeavesTheInterruptedRunForTheNextStart() throws Exception {
        Path project = root.resolve("engine"); Files.createDirectories(project);
        Files.writeString(project.resolve("main.py"), "# fixture engine");
        Path bridge = root.resolve("bridge.py");
        Files.writeString(bridge, "import json,time\nprint(json.dumps({'type':'stage','name':'sot','status':'RUNNING','message':'Checking'}),flush=True)\ntime.sleep(30)\n");
        Path python = Path.of("../.venv/Scripts/python.exe").toAbsolutePath().normalize();
        if (!Files.isRegularFile(python)) python = Path.of("../.venv/bin/python").toAbsolutePath().normalize();
        Path runtime = root.resolve("runtime");
        var qa = new QaService(json, project.toString(), runtime.toString(), bridge.toString(), python.toString(), 60, 1024);
        String id;
        try {
            id = qa.create("input", "watch", null, new MockMultipartFile("file", "fixture.json", "application/json", "[]".getBytes()), null, false).path("id").asText();
            for (int i = 0; i < 200 && !qa.getRun(id).path("progress").path("stage").asText().equals("sot"); i++) Thread.sleep(50);
            assertEquals("sot", qa.getRun(id).path("progress").path("stage").asText());
        } finally { qa.close(); }

        Path folder = runtime.resolve(id);
        Map<String, List<Long>> before = files(folder);
        Thread.sleep(1000);
        assertEquals(before, files(folder), "Nothing may write to the run's folder after close() returns");
        assertEquals("RUNNING", json.readTree(folder.resolve("run.json").toFile()).path("status").asText(),
                "The shutdown must not record the killed process as the run's own failure");

        var next = new QaService(json, project.toString(), runtime.toString(), bridge.toString(), python.toString(), 60, 1024);
        try {
            var run = next.getRun(id);
            assertEquals("FAILED", run.path("status").asText());
            assertTrue(run.path("error").asText().startsWith("The portal stopped before this execution completed."), run.path("error").asText());
        } finally { next.close(); }
    }

    private static Map<String, List<Long>> files(Path folder) throws IOException {
        Map<String, List<Long>> result = new TreeMap<>();
        try (Stream<Path> paths = Files.walk(folder)) {
            for (Path path : paths.filter(Files::isRegularFile).toList())
                result.put(folder.relativize(path).toString(), List.of(Files.size(path), Files.getLastModifiedTime(path).toMillis()));
        }
        return result;
    }
}

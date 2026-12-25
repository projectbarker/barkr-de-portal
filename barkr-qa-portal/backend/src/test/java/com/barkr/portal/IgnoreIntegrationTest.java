package com.barkr.portal;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.mock.web.MockMultipartFile;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import static org.junit.jupiter.api.Assertions.*;

class IgnoreIntegrationTest {
    @TempDir Path runtime;
    final ObjectMapper json = new ObjectMapper();

    @Test void previewIgnoreAndRestoreApplyToEveryFindingForTheSelectedColumn() throws Exception {
        Path portal = Path.of("..").toAbsolutePath().normalize(), project = portal.resolve("../barkr-database-qa").normalize();
        Path python = portal.resolve(".venv/Scripts/python.exe"); if (!Files.isRegularFile(python)) python = portal.resolve(".venv/bin/python");
        QaService qa = new QaService(json, project.toString(), runtime.toString(), portal.resolve("bridge/qa_bridge.py").toString(), python.toString(), 60, 1024);
        try {
            ObjectNode first = (ObjectNode) json.readTree(portal.resolve("../sot_checker/examples/watch_valid.json").normalize().toFile()).get(0);
            first.put("ID", "first-invalid-id");
            ObjectNode second = first.deepCopy().put("ID", "second-invalid-id");
            byte[] input = json.createArrayNode().add(first).add(second).toString().getBytes(StandardCharsets.UTF_8);
            String id = qa.create("input", "watch", null, new MockMultipartFile("file", "columns.json", "application/json", input), null, false).path("id").asText();
            waitFor(qa, id);
            String reportId = detail(qa, id);
            var preview = qa.preview(reportId, 0);
            assertEquals(2, preview.path("activeCount").asInt());
            ObjectNode decision = json.createObjectNode().put("sourceVersion", preview.path("sourceVersion").asText()).put("ignored", true).put("page", 0);
            var ignored = qa.ignoreFinding(reportId, 0, decision);
            assertEquals(0, ignored.path("activeCount").asInt()); assertEquals(2, ignored.path("ignoredCount").asInt());
            assertEquals(0, json.readTree(qa.jsonReportPath(reportId).toFile()).size());
            var restored = qa.ignoreFinding(reportId, 1, decision.put("ignored", false));
            assertEquals(2, restored.path("activeCount").asInt()); assertEquals(0, restored.path("ignoredCount").asInt());
            assertArrayEquals(input, Files.readAllBytes(runtime.resolve(id).resolve("input/columns.json")));
        } finally { qa.close(); }
    }

    @Test void rerunsInheritAcceptedFindingsAndRestoringThemMakesTheNextAttemptValidateNormally() throws Exception {
        Path portal = Path.of("..").toAbsolutePath().normalize(), project = portal.resolve("../barkr-database-qa").normalize();
        Path python = portal.resolve(".venv/Scripts/python.exe"); if (!Files.isRegularFile(python)) python = portal.resolve(".venv/bin/python");
        QaService qa = new QaService(json, project.toString(), runtime.toString(), portal.resolve("bridge/qa_bridge.py").toString(), python.toString(), 60, 1024);
        try {
            ObjectNode record = (ObjectNode) json.readTree(portal.resolve("../sot_checker/examples/watch_valid.json").normalize().toFile()).get(0);
            record.put("ID", "invalid-id"); byte[] input = json.createArrayNode().add(record).toString().getBytes(StandardCharsets.UTF_8);
            String parent = qa.create("input", "watch", null, new MockMultipartFile("file", "rerun.json", "application/json", input), 1, false).path("id").asText();
            waitFor(qa, parent);
            String reportId = detail(qa, parent);
            var preview = qa.preview(reportId, 0);
            ObjectNode decision = json.createObjectNode().put("sourceVersion", preview.path("sourceVersion").asText()).put("ignored", true).put("page", 0);
            qa.ignoreFinding(reportId, 0, decision);
            String child = qa.replay(parent, null, 0).path("id").asText();
            // Decisions are a snapshot: restoring the parent cannot change an already queued rerun.
            qa.ignoreFinding(reportId, 0, decision.deepCopy().put("ignored", false));
            waitFor(qa, child);
            assertEquals(parent, qa.getRun(child).path("parentRunId").asText());
            assertEquals(1, qa.getRun(child).path("counts").path("ignored").asInt());
            assertTrue(java.util.stream.StreamSupport.stream(qa.getRun(child).path("stages").spliterator(), false)
                    .anyMatch(stage -> stage.path("id").asText().equals("sot") && stage.path("status").asText().equals("PASSED")));
            String childReport = detail(qa, child);
            var childPreview = qa.preview(childReport, 0);
            assertEquals(0, childPreview.path("activeCount").asInt());
            assertEquals(1, childPreview.path("ignoredCount").asInt());
            assertEquals(1, qa.preview(childReport, 0, true).path("totalRows").asInt());
            qa.ignoreFinding(childReport, 0, decision.deepCopy().put("sourceVersion", childPreview.path("sourceVersion").asText()).put("ignored", false));
            String restored = qa.replay(child, null, 0).path("id").asText();
            waitFor(qa, restored);
            assertEquals("FAILED", qa.getRun(restored).path("status").asText());
            assertFalse(qa.getRun(restored).has("inheritedIgnoreCount"));
            assertEquals(1, qa.preview(detail(qa, restored), 0).path("activeCount").asInt());
            assertEquals("FAILED", qa.getRun(parent).path("status").asText());
            assertArrayEquals(input, Files.readAllBytes(runtime.resolve(parent).resolve("input/rerun.json")));
        } finally { qa.close(); }
    }

    @Test void aFileSentToPendingAfterAcceptedFindingsPassesSotAgainWhenLoadedFromPendingButNotOnceItChanged() throws Exception {
        Path portal = Path.of("..").toAbsolutePath().normalize(), project = portal.resolve("../barkr-database-qa").normalize();
        Path python = portal.resolve(".venv/Scripts/python.exe"); if (!Files.isRegularFile(python)) python = portal.resolve(".venv/bin/python");
        QaService qa = new QaService(json, project.toString(), runtime.toString(), portal.resolve("bridge/qa_bridge.py").toString(), python.toString(), 60, 1024);
        try (var bucket = new FakeSourceBucket()) {
            qa.setSourceBucket(bucket.client(false));
            ObjectNode record = (ObjectNode) json.readTree(portal.resolve("../sot_checker/examples/watch_valid.json").normalize().toFile()).get(0);
            record.put("ID", "invalid-id"); byte[] input = json.createArrayNode().add(record).toString().getBytes(StandardCharsets.UTF_8);
            String parent = qa.create("input", "watch", null, new MockMultipartFile("file", "carried.json", "application/json", input), null, false).path("id").asText();
            waitFor(qa, parent);
            assertFalse(qa.runDetails(parent).has("sendOffer"), "SOT failed");
            String reportId = detail(qa, parent);
            var preview = qa.preview(reportId, 0);
            qa.ignoreFinding(reportId, 0, json.createObjectNode().put("sourceVersion", preview.path("sourceVersion").asText()).put("ignored", true).put("page", 0));
            String child = qa.replay(parent, null, 0).path("id").asText();
            waitFor(qa, child);
            assertTrue(qa.runDetails(child).path("sendOffer").path("available").asBoolean(), qa.runDetails(child).path("sendOffer").toString());
            var sent = qa.sendToPending(child).path("pending");
            assertEquals(1, sent.path("acceptedFindings").path("groups").asInt());
            assertEquals(child, sent.path("acceptedFindings").path("runId").asText());
            assertArrayEquals(input, bucket.item("Watch/Pending/carried.json").orElseThrow().body(), "The unchanged file goes to Pending");

            // A run from Pending applies the decisions the file's SOT pass relied on, and nothing else.
            String fromPending = qa.sources("input", "pending").get(0).path("id").asText();
            String reloaded = qa.create("input", "watch", fromPending, null, null, false).path("id").asText();
            waitFor(qa, reloaded);
            var run = qa.getRun(reloaded);
            assertEquals(1, run.path("inheritedIgnoreCount").asInt());
            assertTrue(sotStatus(run).equals("PASSED"), run.path("stages").toString());
            assertTrue(run.path("logs").toString().contains("QA accepted on " + child), run.path("logs").toString());
            assertTrue(Files.isRegularFile(runtime.resolve(reloaded).resolve("review/inherited-ignores.json")));

            // The same name with other bytes is not the file QA reviewed: every finding is active again.
            record.put("model", record.path("model").asText() + " II");
            bucket.items.clear();
            bucket.add("Watch/Pending/carried.json", json.createArrayNode().add(record).toString(), 99);
            String changed = qa.create("input", "watch", qa.sources("input", "pending").get(0).path("id").asText(), null, null, false).path("id").asText();
            waitFor(qa, changed);
            var replaced = qa.getRun(changed);
            assertFalse(replaced.has("inheritedIgnoreCount"));
            assertEquals("FAILED", sotStatus(replaced));
            assertTrue(replaced.path("logs").toString().contains("changed since " + child), replaced.path("logs").toString());
        } finally { qa.close(); }
    }

    private static String sotStatus(com.fasterxml.jackson.databind.JsonNode run) {
        for (var stage : run.path("stages")) if (stage.path("id").asText().equals("sot")) return stage.path("status").asText();
        return "";
    }

    private String detail(QaService qa, String id) throws Exception {
        return qa.reports().stream().filter(report -> report.path("runId").asText().equals(id) && report.path("type").asText().equals("QA JSON report")).findFirst().orElseThrow().path("id").asText();
    }
    private void waitFor(QaService qa, String id) throws Exception {
        for (int i = 0; i < 300; i++) {
            if (QaService.TERMINAL.contains(qa.getRun(id).path("status").asText()) && qa.health().path("activeRun").isNull()) return;
            Thread.sleep(100);
        }
        fail("Fixture run did not finish");
    }

    @Test void ignoreAndRestoreSynchronizeNativePreviewExportsAndLegacyRowReviews() throws Exception {
        Path portal = Path.of("..").toAbsolutePath().normalize(), project = portal.resolve("../barkr-database-qa").normalize();
        Path python = portal.resolve(".venv/Scripts/python.exe"); if (!Files.isRegularFile(python)) python = portal.resolve(".venv/bin/python");
        QaService qa = new QaService(json, project.toString(), runtime.toString(), portal.resolve("bridge/qa_bridge.py").toString(), python.toString(), 60, 1024);
        try {
            ObjectNode record = (ObjectNode) json.readTree(portal.resolve("../sot_checker/examples/watch_valid.json").normalize().toFile()).get(0);
            record.put("ID", "invalid-id"); byte[] input = json.createArrayNode().add(record).toString().getBytes(StandardCharsets.UTF_8);
            String id = qa.create("input", "watch", null, new MockMultipartFile("file", "ignored.JSON", "application/json", input), 1, false).path("id").asText();
            for (int i = 0; i < 300; i++) { if (QaService.TERMINAL.contains(qa.getRun(id).path("status").asText()) && qa.health().path("activeRun").isNull()) break; Thread.sleep(100); }
            assertEquals("FAILED", qa.getRun(id).path("status").asText());
            Path evidence = runtime.resolve(id).resolve("artifacts/evidence.json");
            ObjectNode oldEvidence = (ObjectNode) json.readTree(evidence.toFile());
            for (var issue : oldEvidence.path("issues")) ((ObjectNode) issue).remove(java.util.List.of("native_key", "native_issue"));
            json.writeValue(evidence.toFile(), oldEvidence); // Exercise migration of reports produced before Ignore existed.
            var report = qa.reports().stream().filter(item -> item.path("runId").asText().equals(id) && item.path("type").asText().equals("QA JSON report")).findFirst().orElseThrow();
            String reportId = report.path("id").asText(); var preview = qa.preview(reportId, 0);
            assertEquals(1, preview.path("totalRows").asInt());
            Path originalReport = runtime.resolve(id).resolve("artifacts/sot_report_original_issues.json"); byte[] original = Files.readAllBytes(originalReport);
            ReviewService reviews = new ReviewService(qa, json); assertEquals(1, reviews.review(id, "", 1).path("failedRecords").asInt());
            ObjectNode decision = json.createObjectNode().put("sourceVersion", preview.path("sourceVersion").asText()).put("ignored", true).put("page", 0);
            assertEquals(0, qa.ignoreFinding(reportId, 0, decision).path("totalRows").asInt());
            var after = reviews.review(id, "", 1);
            assertEquals(0, after.path("failedRecords").asInt()); assertEquals(1, after.path("ignoredRecords").asInt());
            assertEquals("IGNORED", after.path("records").get(0).path("status").asText()); assertEquals(0, after.path("rows").size());
            assertEquals(1, qa.preview(reportId, 0, true).path("totalRows").asInt());
            assertEquals(0, json.readTree(qa.jsonReportPath(reportId).toFile()).size());
            assertEquals("problematic_key,issue,affected_ids\r\n", Files.readString(qa.reportPath(reportId)));
            assertEquals("FAILED", qa.getRun(id).path("status").asText(), "Review decisions do not rewrite the original execution outcome");
            decision.put("ignored", false);
            assertEquals(1, qa.ignoreFinding(reportId, 0, decision).path("totalRows").asInt());
            assertEquals(1, reviews.review(id, "", 1).path("failedRecords").asInt());
            assertArrayEquals(original, Files.readAllBytes(originalReport)); assertArrayEquals(input, Files.readAllBytes(runtime.resolve(id).resolve("input/ignored.JSON")));
        } finally { qa.close(); }
    }
}

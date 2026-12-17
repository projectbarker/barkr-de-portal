package com.barkr.portal;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.http.HttpStatus;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.web.server.ResponseStatusException;

import java.nio.file.*;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class QaServiceTest {
    @TempDir Path temporary;

    private QaService service() throws Exception {
        Path project = temporary.resolve("engine");
        Files.createDirectories(project.resolve("reports"));
        Files.createDirectories(project.resolve("input"));
        Files.writeString(project.resolve("main.py"), "# test engine");
        Files.writeString(temporary.resolve("bridge.py"), "# test bridge");
        return new QaService(new ObjectMapper(), project.toString(), temporary.resolve("runtime").toString(), temporary.resolve("bridge.py").toString(), "python", 30, 1024);
    }

    @ParameterizedTest @ValueSource(strings = {"load", "check", "input"})
    void selectedUploadKeepsTheOriginalAndPersistsOnlyRequestedSourceRows(String mode) throws Exception {
        try (var close = new ServiceCloser(service())) {
            var qa = close.value;
            String input = "[{\"ID\":\"same\",\"asset_type\":\"Card\"},{\"ID\":\"same\",\"asset_type\":\"Card\"},{\"ID\":\"third\",\"asset_type\":\"Card\"}]";
            var preview = qa.previewListings(mode, null, new MockMultipartFile("file", "cards.json", "application/json", input.getBytes()));
            String previewId = preview.path("previewId").asText();
            assertThrows(ResponseStatusException.class, () -> qa.create(mode, "card", null, null, 1, false, previewId, "[2]"));
            assertThrows(ResponseStatusException.class, () -> qa.create(mode, "card", null, null, null, false, previewId, "[]"));
            var run = qa.create(mode, "card", null, null, null, false, previewId, "[3,2]");
            assertEquals(mode, run.path("mode").asText());
            Path dir = temporary.resolve("runtime").resolve(run.path("id").asText());
            assertEquals("[2,3]", run.path("selectedRows").toString());
            assertEquals("[2,3]", Files.readString(dir.resolve("listing_rows.json")));
            assertEquals(input, Files.readString(dir.resolve("input/cards.json")));
            qa.removeListingPreview(previewId);
            assertTrue(Files.isRegularFile(dir.resolve("input/cards.json")));
            for (int attempt = 0; attempt < 300 && !qa.health().path("activeRun").isNull(); attempt++) Thread.sleep(100);
            assertTrue(qa.health().path("activeRun").isNull());
        }
    }

    @Test void rejectsInvalidModesLimitsAndMixedSourcesBeforeStartingProcess() throws Exception {
        try (var close = new ServiceCloser(service())) {
            QaService qa = close.value;
            assertThrows(ResponseStatusException.class, () -> qa.create("seed-and-verify", "all", null, null, null, false));
            assertThrows(ResponseStatusException.class, () -> qa.create("database", "watch", null, null, -1, false));
            assertThrows(ResponseStatusException.class, () -> qa.create("database", "watch", null, null, 10, true));
            MockMultipartFile upload = new MockMultipartFile("file", "watch.json", "application/json", "[]".getBytes());
            assertThrows(ResponseStatusException.class, () -> qa.create("database", "watch", null, upload, null, false));
            assertThrows(ResponseStatusException.class, () -> qa.create("input", "all", "some-source", upload, null, false));
            assertTrue(qa.listRuns().isEmpty());
        }
    }

    @Test void acceptsExistingLargeBatchesAndEnforcesOneGigabyteBoundary() throws Exception {
        try (var close = new ServiceCloser(service())) {
            QaService qa = close.value;
            assertDoesNotThrow(() -> qa.validateFileSize(575L * 1024 * 1024));
            assertDoesNotThrow(() -> qa.validateFileSize(1024L * 1024 * 1024));
            var exception = assertThrows(ResponseStatusException.class, () -> qa.validateFileSize(1024L * 1024 * 1024 + 1));
            assertEquals(HttpStatus.PAYLOAD_TOO_LARGE, exception.getStatusCode());
            assertEquals(1024, qa.health().path("maxUploadMB").asInt());
        }
    }

    @Test void healthTellsTheDeployWhetherARunIsActiveAndConfigurationReportsHostedMode() throws Exception {
        try (var close = new ServiceCloser(service())) {
            QaService qa = close.value;
            assertFalse(qa.health().path("runActive").asBoolean(true));
            assertFalse(qa.configuration().path("managed").asBoolean(true));
            qa.setManagedConfig(true);
            assertTrue(qa.configuration().path("managed").asBoolean());
            assertFalse(qa.configuration().toString().contains(".env"));
        }
    }

    @Test void jsonRunsIncludeSotThenPushThenDatabaseQaAndReports() throws Exception {
        try (var close = new ServiceCloser(service())) {
            MockMultipartFile upload = new MockMultipartFile("file", "watch.json", "application/json", "[]".getBytes());
            var run = close.value.create("check", "watch", null, upload, null, false);
            assertEquals("validation", run.path("stages").get(0).path("id").asText());
            assertEquals("sot", run.path("stages").get(1).path("id").asText());
            assertEquals("push", run.path("stages").get(2).path("id").asText());
            assertEquals("Pushing data to DB", run.path("stages").get(2).path("label").asText());
            assertEquals("qa", run.path("stages").get(3).path("id").asText());
            assertEquals("reports", run.path("stages").get(4).path("id").asText());
            assertEquals(5, run.path("stages").size());
            for (int attempt = 0; attempt < 300 && !close.value.health().path("activeRun").isNull(); attempt++) Thread.sleep(100);
            assertTrue(close.value.health().path("activeRun").isNull(), "QA worker must finish before the temporary workspace is removed");
        }
    }

    @Test void directLoadingOnlyHasJsonPushAndReportStages() throws Exception {
        try (var close = new ServiceCloser(service())) {
            var upload = new MockMultipartFile("file", "cards.json", "application/json", "[]".getBytes());
            var run = close.value.create("load", "card", null, upload, null, false);
            assertEquals(3, run.path("stages").size());
            assertEquals("validation", run.path("stages").get(0).path("id").asText());
            assertEquals("push", run.path("stages").get(1).path("id").asText());
            assertEquals("reports", run.path("stages").get(2).path("id").asText());
            for (int attempt = 0; attempt < 300 && !close.value.health().path("activeRun").isNull(); attempt++) Thread.sleep(100);
            assertTrue(close.value.health().path("activeRun").isNull());
        }
    }

    @Test void preservesFilenameStemButCannotEscapeRunDirectory() {
        assertEquals("artwork.json", QaService.safeName("C:\\outside\\artwork.json"));
        assertEquals("watch.json", QaService.safeName("../../watch.json"));
        assertThrows(ResponseStatusException.class, () -> QaService.safeName("file.exe"));
    }

    @Test void previewsQuotedMultilineCsvAndRejectsUnregisteredPaths() throws Exception {
        try (var close = new ServiceCloser(service())) {
            QaService qa = close.value;
            Files.writeString(temporary.resolve("engine/reports/example.csv"), "\uFEFFid,message\n1,\"First line\nsecond line, with comma\"\n");
            var reports = qa.reports();
            assertEquals(1, reports.size());
            var preview = qa.preview(reports.get(0).path("id").asText());
            assertEquals("id", preview.path("columns").get(0).asText());
            assertEquals("First line\nsecond line, with comma", preview.path("rows").get(0).get(1).asText());
            assertThrows(ResponseStatusException.class, () -> qa.reportPath("../../.env"));
        }
    }

    @Test void recoversInterruptedRunAndSkipsDownstreamStages() throws Exception {
        Path dir = temporary.resolve("runtime/RUN-TEST");
        Files.createDirectories(dir);
        Files.writeString(dir.resolve("run.json"), "{\"id\":\"RUN-TEST\",\"status\":\"RUNNING\",\"stages\":[{\"id\":\"validation\",\"status\":\"RUNNING\"},{\"id\":\"qa\",\"status\":\"PENDING\"}],\"logs\":[]}");
        try (var close = new ServiceCloser(service())) {
            var run = close.value.getRun("RUN-TEST");
            assertEquals("FAILED", run.path("status").asText());
            assertEquals("SKIPPED", run.path("stages").get(1).path("status").asText());
            assertTrue(run.has("completedAt"));
        }
    }

    @Test void recoversCompletedLoadReportsAfterAStatusRenameFailureWithoutRerunningTheLoader() throws Exception {
        Path dir = completedLoadFixture("FAILED");
        byte[] originalReport = Files.readAllBytes(dir.resolve("artifacts/run_summary.csv"));
        try (var close = new ServiceCloser(service())) {
            var run = close.value.getRun("RUN-SAVE");
            assertEquals("PASSED", run.path("status").asText());
            assertEquals(2, run.path("counts").path("skipped").asInt());
            assertEquals(2, run.path("counts").path("processed").asInt());
            assertEquals(0, run.path("counts").path("loaded").asInt());
            assertFalse(run.has("error"));
            assertTrue(run.path("recoveredFromReports").asBoolean());
            assertEquals("PASSED", run.path("stages").get(1).path("status").asText());
            assertTrue(close.value.health().path("activeRun").isNull());
            assertEquals(2, close.value.reports().size());
        }
        assertArrayEquals(originalReport, Files.readAllBytes(dir.resolve("artifacts/run_summary.csv")));
    }

    @Test void statusSaveFailuresCannotStopReportEventsOrLoseTheFinalDuplicateCounts() throws Exception {
        try (var close = new ServiceCloser(service())) {
            var qa = close.value;
            synchronized (qa) {
                var upload = new MockMultipartFile("file", "cards.json", "application/json", "[]".getBytes());
                String id = qa.create("load", "card", null, upload, 10, false).path("id").asText();
                Path dir = temporary.resolve("runtime").resolve(id);
                Files.delete(dir.resolve("run.json"));
                for (String blocked : List.of("run.json", "run.pending.json")) {
                    Files.createDirectory(dir.resolve(blocked));
                    Files.writeString(dir.resolve(blocked).resolve("blocker"), "Simulate an unavailable status path");
                }
                assertDoesNotThrow(() -> qa.accept(id, "{\"type\":\"stage\",\"name\":\"reports\",\"status\":\"PASSED\",\"message\":\"Loading report ready\"}"));
                assertDoesNotThrow(() -> qa.accept(id, "{\"type\":\"result\",\"status\":\"PASSED\",\"counts\":{\"records\":10,\"loaded\":0,\"skipped\":10,\"failed\":0,\"processed\":10}}"));
                var finished = qa.getRun(id);
                assertEquals("PASSED", finished.path("status").asText());
                assertEquals(10, finished.path("counts").path("skipped").asInt());
                assertEquals("PASSED", finished.path("stages").get(2).path("status").asText());
                assertTrue(finished.has("stateSaveWarning"));
                assertFalse(finished.has("error"));
            }
        }
    }

    @Test void incompleteReportsCannotOverrideAFailedRun() throws Exception {
        Path dir = completedLoadFixture("FAILED");
        Files.writeString(dir.resolve("artifacts/run_summary.csv"), "run_id,status,records,loaded,skipped,failed\nRUN-SAVE,PASSED,99,0,99,0\n");
        try (var close = new ServiceCloser(service())) {
            assertEquals("FAILED", close.value.getRun("RUN-SAVE").path("status").asText());
            assertFalse(close.value.getRun("RUN-SAVE").has("recoveredFromReports"));
        }
    }

    @Test void completedLoadRecoversEvenAfterAnEarlierRestartMarkedItInterrupted() throws Exception {
        Path dir = completedLoadFixture("FAILED");
        var state = (com.fasterxml.jackson.databind.node.ObjectNode) new ObjectMapper().readTree(dir.resolve("run.json").toFile());
        state.put("error", "The portal stopped before this execution completed. Start a new run.");
        new ObjectMapper().writeValue(dir.resolve("run.json").toFile(), state);
        try (var close = new ServiceCloser(service())) {
            var run = close.value.getRun("RUN-SAVE");
            assertEquals("PASSED", run.path("status").asText());
            assertEquals(2, run.path("counts").path("skipped").asInt());
            assertTrue(run.path("recoveredFromReports").asBoolean());
        }
    }

    @Test void cancellationIsPreservedEvenWhenCompletedReportsExist() throws Exception {
        completedLoadFixture("CANCELLED");
        try (var close = new ServiceCloser(service())) {
            assertEquals("CANCELLED", close.value.getRun("RUN-SAVE").path("status").asText());
            assertFalse(close.value.getRun("RUN-SAVE").has("recoveredFromReports"));
        }
    }

    private Path completedLoadFixture(String status) throws Exception {
        Path dir = temporary.resolve("runtime/RUN-SAVE");
        Files.createDirectories(dir.resolve("artifacts"));
        Files.writeString(dir.resolve("run.json"), "{\"id\":\"RUN-SAVE\",\"filename\":\"cards.json\",\"mode\":\"load\",\"status\":\"" + status
                + "\",\"error\":\"Unable to execute QA: run.json.tmp -> run.json\",\"counts\":{\"skipped\":0},\"stages\":[{\"id\":\"push\",\"status\":\"PASSED\"},{\"id\":\"reports\",\"status\":\"FAILED\"}],\"logs\":[]}");
        Files.writeString(dir.resolve("artifacts/evidence.json"), "{\"mode\":\"load\",\"summary\":{\"run_id\":\"RUN-SAVE\",\"status\":\"PASSED\",\"push_status\":\"PASSED\",\"records\":2,\"loaded\":0,\"skipped\":2,\"failed\":0,\"processed\":2,\"not_processed\":0,\"end_time\":\"2026-12-02T14:21:49Z\"},\"rows\":[{\"action\":\"skipped\"},{\"action\":\"skipped\"}]}");
        Files.writeString(dir.resolve("artifacts/run_summary.csv"), "run_id,status,records,loaded,skipped,failed\nRUN-SAVE,PASSED,2,0,2,0\n");
        Files.writeString(dir.resolve("artifacts/detailed_report.csv"), "record_id,status\none,PASS\ntwo,PASS\n");
        Files.writeString(dir.resolve("artifacts/load_results.csv"), "record_id,action\none,skipped\ntwo,skipped\n");
        return dir;
    }

    @Test void sotFindingsPreviewUsesGroupedSummaryAndKeepsTheDetailedDownload() throws Exception {
        try (var close = new ServiceCloser(service())) {
            Path reports = temporary.resolve("engine/reports");
            Path detail = reports.resolve("sot_findings.csv");
            Files.writeString(detail, "record_id,column_name,message\nrecord-1,source_name,Unapproved source\n");
            Files.writeString(reports.resolve("sot_failure_summary.csv"), "failure_type,column_name,affected_records,finding_count\nSource is not in the allowed list,source_name,5,5\n");
            var report = close.value.reports().stream().filter(r -> r.path("name").asText().equals("sot_findings.csv")).findFirst().orElseThrow();
            var preview = close.value.preview(report.path("id").asText());
            assertEquals("sot_summary", preview.path("kind").asText());
            assertTrue(preview.path("downloadIncludesAllFindings").asBoolean());
            assertEquals("failure_type", preview.path("columns").get(0).asText());
            assertEquals("5", preview.path("rows").get(0).get(2).asText());
            assertEquals(detail.toAbsolutePath(), close.value.reportPath(report.path("id").asText()));
        }
    }

    @Test void eachRunExposesOnlySummaryAndCombinedDetailsWithStatus() throws Exception {
        Path dir = temporary.resolve("runtime/RUN-WARNING");
        Files.createDirectories(dir.resolve("artifacts"));
        Files.writeString(dir.resolve("run.json"), "{\"id\":\"RUN-WARNING\",\"filename\":\"watch.json\",\"mode\":\"check\",\"asset\":\"watch\",\"status\":\"FAILED\",\"stages\":[],\"logs\":[]}");
        Path detail = dir.resolve("artifacts/detailed_report.csv");
        Files.writeString(detail, "stage,status,severity,record_id,column_name,message\nSOT,WARNING,WARNING,record-1,source_name,Accepted Hindman\nSOT,FAIL,ERROR,record-2,sale_date,Invalid date\n");
        Files.writeString(dir.resolve("artifacts/run_summary.csv"), "row_type,status,records,detail_errors,detail_warnings\nRUN,FAILED,2,1,1\n");
        Files.writeString(dir.resolve("artifacts/sot_warnings.csv"), "record_id,column_name,message\nrecord-1,source_name,Accepted Hindman\n");
        Files.writeString(dir.resolve("artifacts/sot_warning_summary.csv"), "failure_type,column_name,affected_records,finding_count\nAccepted historical source name,source_name,5,5\n");
        Files.writeString(dir.resolve("artifacts/sot_findings.csv"), "record_id,column_name,message\nrecord-2,sale_date,Invalid date\n");
        Files.writeString(dir.resolve("artifacts/sot_failure_summary.csv"), "failure_type,column_name,affected_records,finding_count\nInvalid date,sale_date,1,1\n");
        try (var close = new ServiceCloser(service())) {
            var reports = close.value.reports();
            assertEquals(2, reports.size());
            var report = reports.stream().filter(r -> r.path("name").asText().endsWith("_detailed_report.csv")).findFirst().orElseThrow();
            assertEquals("FAILED", report.path("status").asText());
            assertEquals("Detailed findings", report.path("type").asText());
            var preview = close.value.preview(report.path("id").asText());
            assertEquals("detailed_report", preview.path("kind").asText());
            assertEquals("WARNING", preview.path("rows").get(0).get(1).asText());
            assertEquals("FAIL", preview.path("rows").get(1).get(1).asText());
            assertEquals(detail.toAbsolutePath(), close.value.reportPath(report.path("id").asText()));
            var summary = reports.stream().filter(r -> r.path("name").asText().endsWith("_run_summary.csv")).findFirst().orElseThrow();
            assertEquals("pipeline_summary", close.value.preview(summary.path("id").asText()).path("kind").asText());
        }
    }

    @Test void nativeJsonPresentationUsesExactKeysAndKeepsAllGeneratedEvidenceUntouched() throws Exception {
        Path dir = temporary.resolve("runtime/RUN-NATIVE");
        Files.createDirectories(dir.resolve("artifacts"));
        Files.writeString(dir.resolve("run.json"), "{\"id\":\"RUN-NATIVE\",\"filename\":\"artwork.json\",\"mode\":\"check\",\"asset\":\"artwork\",\"status\":\"FAILED\",\"stages\":[],\"logs\":[]}");
        Path original = dir.resolve("artifacts/sot_report_original_issues.json");
        Files.writeString(original, "[{\"problematic_key\":\"creation_year_start\",\"issue\":\"Key is out of order.\",\"affected_ids\":[\"one\",\"two\",\"three\"]}]");
        Path generatedCsv = dir.resolve("artifacts/detailed_report.csv");
        Files.writeString(generatedCsv, "record_id,issue\none,Old generated report\n");
        Files.writeString(dir.resolve("artifacts/run_summary.csv"), "status,records\nFAILED,3\n");
        byte[] before = Files.readAllBytes(original), oldCsv = Files.readAllBytes(generatedCsv);
        try (var close = new ServiceCloser(service())) {
            var reports = close.value.reports();
            assertEquals(2, reports.size());
            var report = reports.stream().filter(r -> r.path("type").asText().equals("QA JSON report")).findFirst().orElseThrow();
            assertTrue(report.path("hasJson").asBoolean());
            assertEquals(original.toAbsolutePath(), close.value.jsonReportPath(report.path("id").asText()));
            var summaryReport = reports.stream().filter(r -> r.path("type").asText().equals("Run summary")).findFirst().orElseThrow();
            assertFalse(summaryReport.path("hasJson").asBoolean());
            assertThrows(ResponseStatusException.class, () -> close.value.jsonReportPath(summaryReport.path("id").asText()));
            assertTrue(report.path("name").asText().endsWith("_detailed_report.csv"));
            var preview = close.value.preview(report.path("id").asText());
            assertEquals("native_qa_report", preview.path("kind").asText());
            assertEquals("problematic_key", preview.path("columns").get(0).asText());
            assertEquals("issue", preview.path("columns").get(1).asText());
            assertEquals("affected_ids", preview.path("columns").get(2).asText());
            assertEquals(1, preview.path("rows").size());
            assertEquals(3, preview.path("affectedIdCounts").get(0).asInt());
            var ids = close.value.affectedIds(report.path("id").asText(), 0, 0);
            assertEquals("three", ids.path("affected_ids").get(2).asText());
            Path download = close.value.reportPath(report.path("id").asText());
            assertNotEquals(generatedCsv.toAbsolutePath(), download);
            assertTrue(Files.readString(download).startsWith("problematic_key,issue,affected_ids"));
        }
        assertArrayEquals(before, Files.readAllBytes(original));
        assertArrayEquals(oldCsv, Files.readAllBytes(generatedCsv));
    }

    @Test void databaseReportsUseStoredDatabaseAndActualCheckedCount() throws Exception {
        Path dir = temporary.resolve("runtime/RUN-DBTEST");
        Files.createDirectories(dir.resolve("artifacts"));
        Files.writeString(dir.resolve("run.json"), "{\"id\":\"RUN-DBTEST\",\"filename\":\"Database discovery\",\"mode\":\"database\",\"asset\":\"artwork\",\"databaseName\":\"barkr_qa\",\"limit\":100,\"status\":\"PASSED\",\"counts\":{\"records\":50},\"stages\":[],\"logs\":[]}");
        Files.writeString(dir.resolve("artifacts/run_summary.csv"), "records,status\n50,PASSED\n");
        try (var close = new ServiceCloser(service())) {
            QaService qa = close.value;
            assertEquals("artwork_barkr_qa_50_listings_dbconnect", qa.getRun("RUN-DBTEST").path("filename").asText());
            var report = qa.reports().get(0);
            assertEquals("artwork_barkr_qa_50_listings_dbconnect_RUN-DBTEST_run_summary.csv", report.path("name").asText());
            assertEquals(dir.resolve("artifacts/run_summary.csv").toAbsolutePath(), qa.reportPath(report.path("id").asText()));
        }
    }

    @Test void olderDatabaseRunsDoNotInventDatabaseNamesOrSelectedCounts() throws Exception {
        ObjectMapper mapper = new ObjectMapper();
        var older = (com.fasterxml.jackson.databind.node.ObjectNode) mapper.readTree("{\"id\":\"RUN-OLD\",\"mode\":\"database\",\"asset\":\"artwork\",\"status\":\"PASSED\",\"counts\":{\"records\":50}}");
        assertEquals("artwork_50_listings_dbconnect_RUN-OLD_run_summary.csv", QaService.reportFilename(older, "run_summary.csv"));
        var failed = (com.fasterxml.jackson.databind.node.ObjectNode) mapper.readTree("{\"mode\":\"database\",\"asset\":\"watch\",\"limit\":50,\"status\":\"FAILED\",\"counts\":{\"records\":0}}");
        assertEquals("watch_unknown_listings_dbconnect", QaService.databaseSourceLabel(failed));
        failed.put("listingCountKnown", true);
        assertEquals("watch_0_listings_dbconnect", QaService.databaseSourceLabel(failed));
    }

    @Test void jsonReportNamesKeepTheirOriginalFilenameAndDatabaseNamesAreSafe() throws Exception {
        ObjectMapper mapper = new ObjectMapper();
        var input = (com.fasterxml.jackson.databind.node.ObjectNode) mapper.readTree("{\"id\":\"RUN-JSON\",\"mode\":\"check\",\"filename\":\"watch_feed.json\",\"databaseName\":\"qa\"}");
        assertEquals("RUN-JSON_watch_feed_run_summary.csv", QaService.reportFilename(input, "run_summary.csv"));
        var database = (com.fasterxml.jackson.databind.node.ObjectNode) mapper.readTree("{\"mode\":\"database\",\"asset\":\"all\",\"databaseName\":\"qa/name with spaces\",\"status\":\"RUNNING\"}");
        assertEquals("all_assets_qa_name_with_spaces_pending_listings_dbconnect", QaService.databaseSourceLabel(database));
    }

    @Test void rejectsForeignOriginsAndAcceptsLocalDevelopmentProxy() {
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.setScheme("http"); request.setServerName("127.0.0.1"); request.setServerPort(8080);
        assertTrue(RequestBoundary.allowed("http://127.0.0.1:8080", request));
        assertTrue(RequestBoundary.allowed("http://localhost:4200", request));
        assertFalse(RequestBoundary.allowed("https://untrusted.example", request));
        assertFalse(RequestBoundary.allowed("null", request));
    }

    private static class ServiceCloser implements AutoCloseable {
        final QaService value;
        ServiceCloser(QaService value) { this.value = value; }
        public void close() { value.close(); }
    }
}

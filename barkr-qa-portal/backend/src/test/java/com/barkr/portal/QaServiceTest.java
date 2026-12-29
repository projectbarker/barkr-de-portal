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

    @Test void sotOnlyRunsHaveNoLoadingConnectionOrQaStage() throws Exception {
        try (var close = new ServiceCloser(service())) {
            var upload = new MockMultipartFile("file", "sot.json", "application/json", "[]".getBytes());
            var run = close.value.create("input", "all", null, upload, null, false);
            assertEquals(List.of("validation", "sot", "reports"), run.path("stages").findValuesAsText("id"));
            awaitIdle(close.value);
            assertFalse(close.value.runDetails(run.path("id").asText()).path("resume").path("available").asBoolean());
        }
    }

    private QaService service() throws Exception { return service("# test bridge"); }

    private QaService service(String bridge) throws Exception {
        Path project = temporary.resolve("engine");
        Files.createDirectories(project.resolve("reports"));
        Files.createDirectories(project.resolve("input"));
        Files.writeString(project.resolve("main.py"), "# test engine");
        Files.writeString(temporary.resolve("bridge.py"), bridge);
        return new QaService(new ObjectMapper(), project.toString(), temporary.resolve("runtime").toString(), temporary.resolve("bridge.py").toString(), "python", 30, 1024);
    }

    @ParameterizedTest @ValueSource(strings = {"input", "check", "load", "database"})
    void runStarterIsCapturedFromTheSessionAndSurvivesReload(String mode) throws Exception {
        var previous = org.springframework.security.core.context.SecurityContextHolder.getContext();
        String id;
        try (var close = new ServiceCloser(service())) {
            var context = org.springframework.security.core.context.SecurityContextHolder.createEmptyContext();
            context.setAuthentication(org.springframework.security.authentication.UsernamePasswordAuthenticationToken.authenticated(
                    "operator@example.test", null, List.of(new org.springframework.security.core.authority.SimpleGrantedAuthority("ROLE_ADMIN"))));
            org.springframework.security.core.context.SecurityContextHolder.setContext(context);
            try {
                var upload = new MockMultipartFile("file", "watch.json", "application/json", "[]".getBytes());
                var run = close.value.create(mode, "watch", null, mode.equals("database") ? null : upload, null, false);
                id = run.path("id").asText();
                assertEquals("operator@example.test", run.path("startedBy").asText());
            } finally { org.springframework.security.core.context.SecurityContextHolder.setContext(previous); }
            awaitIdle(close.value);
            assertEquals("operator@example.test", close.value.listRuns().get(0).path("startedBy").asText());
            var saved = new ObjectMapper().readTree(temporary.resolve("runtime").resolve(id).resolve("run.json").toFile());
            assertEquals("operator@example.test", saved.path("startedBy").asText());
        }
        try (var reloaded = new ServiceCloser(service())) {
            assertEquals("operator@example.test", reloaded.value.runDetails(id).path("startedBy").asText());
        }
    }

    @Test void rerunRecordsTheCurrentOperatorInsteadOfCopyingTheParentStarter() throws Exception {
        var previous = org.springframework.security.core.context.SecurityContextHolder.getContext();
        try (var close = new ServiceCloser(service())) {
            var context = org.springframework.security.core.context.SecurityContextHolder.createEmptyContext();
            org.springframework.security.core.context.SecurityContextHolder.setContext(context);
            try {
                context.setAuthentication(org.springframework.security.authentication.UsernamePasswordAuthenticationToken.authenticated("first@example.test", null, List.of(new org.springframework.security.core.authority.SimpleGrantedAuthority("ROLE_ADMIN"))));
                var upload = new MockMultipartFile("file", "watch.json", "application/json", "[]".getBytes());
                var first = close.value.create("input", "watch", null, upload, null, false);
                awaitIdle(close.value);
                context.setAuthentication(org.springframework.security.authentication.UsernamePasswordAuthenticationToken.authenticated("second@example.test", null, List.of(new org.springframework.security.core.authority.SimpleGrantedAuthority("ROLE_ADMIN"))));
                var rerun = close.value.replay(first.path("id").asText(), null, 0);
                assertEquals("second@example.test", rerun.path("startedBy").asText());
                assertEquals(first.path("id").asText(), rerun.path("parentRunId").asText());
                assertEquals("first@example.test", close.value.getRun(first.path("id").asText()).path("startedBy").asText());
                awaitIdle(close.value);
            } finally { org.springframework.security.core.context.SecurityContextHolder.setContext(previous); }
        }
    }

    @ParameterizedTest @ValueSource(booleans = {false, true})
    void anUnrecordedStarterIsNeverReplacedWithAnAnonymousOrCurrentViewer(boolean anonymous) throws Exception {
        var previous = org.springframework.security.core.context.SecurityContextHolder.getContext();
        String id;
        try (var close = new ServiceCloser(service())) {
            var context = org.springframework.security.core.context.SecurityContextHolder.createEmptyContext();
            if (anonymous) context.setAuthentication(new org.springframework.security.authentication.AnonymousAuthenticationToken(
                    "test", "anonymousUser", List.of(new org.springframework.security.core.authority.SimpleGrantedAuthority("ROLE_ANONYMOUS"))));
            org.springframework.security.core.context.SecurityContextHolder.setContext(context);
            try {
                var run = close.value.create("database", "watch", null, null, null, false);
                id = run.path("id").asText();
                assertFalse(run.has("startedBy"));
            } finally { org.springframework.security.core.context.SecurityContextHolder.setContext(previous); }
            awaitIdle(close.value);
        }
        var viewer = org.springframework.security.core.context.SecurityContextHolder.createEmptyContext();
        viewer.setAuthentication(org.springframework.security.authentication.UsernamePasswordAuthenticationToken.authenticated("viewer@example.test", null, List.of(new org.springframework.security.core.authority.SimpleGrantedAuthority("ROLE_ADMIN"))));
        org.springframework.security.core.context.SecurityContextHolder.setContext(viewer);
        try (var reloaded = new ServiceCloser(service())) {
            assertFalse(reloaded.value.getRun(id).has("startedBy"));
            assertFalse(reloaded.value.listRuns().get(0).has("startedBy"));
        } finally { org.springframework.security.core.context.SecurityContextHolder.setContext(previous); }
    }

    private static void awaitIdle(QaService qa) throws Exception {
        for (int attempt = 0; attempt < 300 && qa.health().path("runActive").asBoolean(); attempt++) Thread.sleep(100);
        assertFalse(qa.health().path("runActive").asBoolean(), "The fixture bridge must finish before closing the test workspace");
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

    @ParameterizedTest @ValueSource(booleans = {false, true})
    void reportLibraryUsesTheRunStarterForEveryReportAndLeavesUnrecordedOwnersEmpty(boolean nativeSot) throws Exception {
        for (String id : List.of("RUN-OWNED", "RUN-OLDER")) {
            Path dir = temporary.resolve("runtime").resolve(id);
            Files.createDirectories(dir.resolve("artifacts"));
            var run = new ObjectMapper().createObjectNode().put("id", id).put("filename", "artwork.json")
                    .put("mode", "input").put("asset", "artwork").put("status", "PASSED");
            run.putArray("stages"); run.putArray("logs");
            if (id.equals("RUN-OWNED")) run.put("startedBy", "operator@example.test");
            Files.writeString(dir.resolve("run.json"), run.toString());
            Files.writeString(dir.resolve("artifacts/detailed_report.csv"), "status,message\nPASS,Verified\n");
            if (id.equals("RUN-OWNED")) {
                Files.writeString(dir.resolve("artifacts/run_summary.csv"), "status,records\nPASSED,5\n");
                if (nativeSot) {
                    Files.writeString(dir.resolve("artifacts/sot_report_original_issues.json"), "[]");
                    for (String name : List.of("database_qa.csv", "qa_findings.csv", "execution_failure.csv"))
                        Files.writeString(dir.resolve("artifacts").resolve(name), "status,message\nPASS,Verified\n");
                }
            }
        }
        var previous = org.springframework.security.core.context.SecurityContextHolder.getContext();
        var viewer = org.springframework.security.core.context.SecurityContextHolder.createEmptyContext();
        viewer.setAuthentication(org.springframework.security.authentication.UsernamePasswordAuthenticationToken.authenticated("viewer@example.test", null, List.of(new org.springframework.security.core.authority.SimpleGrantedAuthority("ROLE_ADMIN"))));
        org.springframework.security.core.context.SecurityContextHolder.setContext(viewer);
        try (var close = new ServiceCloser(service())) {
            // Even a legacy filename resembling a portal report must not inherit that run's user.
            Files.writeString(temporary.resolve("engine/reports/RUN-OWNED_sot_report.csv"), "status\nPASS\n");
            var reports = close.value.reports();
            var owned = reports.stream().filter(r -> r.path("runId").asText().equals("RUN-OWNED")).toList();
            assertEquals(nativeSot ? 5 : 2, owned.size());
            for (var report : owned) assertEquals("operator@example.test", report.path("startedBy").asText());
            var unknown = reports.stream().filter(r -> !r.path("runId").asText().equals("RUN-OWNED")).toList();
            assertEquals(2, unknown.size());
            for (var report : unknown) assertFalse(report.has("startedBy"));
        } finally { org.springframework.security.core.context.SecurityContextHolder.setContext(previous); }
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
            assertTrue(report.path("name").asText().endsWith("_sot_report.csv"));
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

    @ParameterizedTest @ValueSource(strings = {"database_qa.csv", "qa_findings.csv", "execution_failure.csv"})
    void laterStageFailuresRemainVisibleAndDownloadableAfterAllSotFindingsAreIgnored(String stageName) throws Exception {
        Path dir = temporary.resolve("runtime/RUN-STAGES"), artifacts = dir.resolve("artifacts");
        Files.createDirectories(artifacts);
        Files.writeString(dir.resolve("run.json"), "{\"id\":\"RUN-STAGES\",\"filename\":\"artwork.json\",\"mode\":\"check\",\"asset\":\"artwork\",\"status\":\"FAILED\",\"stages\":[],\"logs\":[]}");
        Files.writeString(artifacts.resolve("sot_report_original_issues.json"), "[{\"problematic_key\":\"data_source\",\"issue\":\"Invalid source\",\"affected_ids\":[\"failed-0\"]}]");
        Files.writeString(artifacts.resolve("run_summary.csv"), "status,failed\nFAILED,10\n");
        Files.writeString(artifacts.resolve("detailed_report.csv"), "stage,status\nSOT,IGNORED\n");
        StringBuilder csv = new StringBuilder("json_id,field,status,expected_value,actual_value,reason\n");
        ObjectMapper mapper = new ObjectMapper();
        var evidenceRows = mapper.createArrayNode();
        // Failures beyond the normal 100-row preview limit must still be shown first.
        for (int i = 0; i < 130; i++) {
            boolean failed = i >= 120;
            String id = (failed ? "failed-" + (i - 120) : "passed-" + i), status = failed ? "FAIL" : "PASS";
            csv.append(id).append(",data_source,").append(status).append(",auction,Auction,Database comparison\n");
            evidenceRows.addObject().put("json_id", id).put("field", "data_source").put("status", status);
        }
        Path stagePath = artifacts.resolve(stageName), evidence = artifacts.resolve("evidence.json");
        Files.writeString(stagePath, csv);
        mapper.writeValue(evidence.toFile(), mapper.createObjectNode().set("rows", evidenceRows));
        byte[] csvBefore = Files.readAllBytes(stagePath), jsonBefore = Files.readAllBytes(evidence);
        try (var close = new ServiceCloser(service())) {
            var qa = close.value;
            var reports = qa.reports();
            assertEquals(3, reports.size());
            var sot = reports.stream().filter(r -> r.path("type").asText().equals("QA JSON report")).findFirst().orElseThrow();
            String sotId = sot.path("id").asText();
            var preview = qa.preview(sotId);
            qa.ignoreFinding(sotId, 0, mapper.createObjectNode().put("sourceVersion", preview.path("sourceVersion").asText()).put("ignored", true));
            assertEquals(0, qa.preview(sotId).path("activeCount").asInt());
            assertEquals(0, mapper.readTree(qa.jsonReportPath(sotId).toFile()).size());

            var stage = qa.reports().stream().filter(r -> r.path("name").asText().endsWith("_" + stageName)).findFirst().orElseThrow();
            String reportId = stage.path("id").asText();
            var actual = qa.preview(reportId);
            assertEquals("stage_findings", actual.path("kind").asText());
            assertEquals(stage.path("type"), actual.path("title"));
            assertEquals(10, actual.path("findings").asInt());
            assertEquals(130, actual.path("totalRows").asInt());
            assertTrue(actual.path("truncated").asBoolean());
            assertEquals(100, actual.path("rows").size());
            assertEquals("status", actual.path("columns").get(0).asText());
            assertEquals("json_id", actual.path("columns").get(1).asText());
            assertEquals("FAIL", actual.path("rows").get(0).get(0).asText());
            assertEquals("failed-0", actual.path("rows").get(0).get(1).asText());
            assertEquals("failed-9", actual.path("rows").get(9).get(1).asText());
            assertEquals("PASS", actual.path("rows").get(10).get(0).asText());
            assertEquals("passed-0", actual.path("rows").get(10).get(1).asText());
            // Only the JSON QA CSV leaves out the checks that passed, so only its preview says how many ran.
            assertEquals(stageName.equals("qa_findings.csv"), actual.path("onlyFindings").asBoolean());
            assertArrayEquals(csvBefore, Files.readAllBytes(qa.reportPath(reportId)));
            if (stageName.equals("execution_failure.csv")) assertFalse(stage.path("hasJson").asBoolean());
            else {
                assertTrue(stage.path("hasJson").asBoolean());
                assertArrayEquals(jsonBefore, Files.readAllBytes(qa.jsonReportPath(reportId)));
            }
        }
        assertArrayEquals(csvBefore, Files.readAllBytes(stagePath));
        assertArrayEquals(jsonBefore, Files.readAllBytes(evidence));
    }

    @Test void aCleanJsonQaReportSaysHowManyChecksRanAndPassed() throws Exception {
        Path dir = temporary.resolve("runtime/RUN-CLEANQA"), artifacts = dir.resolve("artifacts");
        Files.createDirectories(artifacts);
        Files.writeString(dir.resolve("run.json"), "{\"id\":\"RUN-CLEANQA\",\"filename\":\"artwork.json\",\"mode\":\"input\",\"asset\":\"artwork\",\"status\":\"PASSED\",\"counts\":{\"records\":5,\"checks\":410,\"passed\":410,\"failed\":0},\"stages\":[],\"logs\":[]}");
        Files.writeString(artifacts.resolve("sot_report_original_issues.json"), "[]");
        // The bridge writes only the checks that did not pass, so a clean file leaves the header alone.
        Files.writeString(artifacts.resolve("qa_findings.csv"), "qa_run_id,table_name,record_id,column_name,rule_id,rule_name,category,severity,status,actual_value,expected_value,message\n");
        try (var close = new ServiceCloser(service())) {
            QaService qa = close.value;
            var report = qa.reports().stream().filter(r -> r.path("type").asText().equals("JSON QA results")).findFirst().orElseThrow();
            var preview = qa.preview(report.path("id").asText());
            assertEquals("stage_findings", preview.path("kind").asText());
            assertEquals(0, preview.path("totalRows").asInt());
            assertEquals(0, preview.path("findings").asInt());
            assertTrue(preview.path("onlyFindings").asBoolean());
            assertEquals(410, preview.path("checks").asLong());
            assertEquals(5, preview.path("records").asLong());
        }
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

    /** Logs the arguments the portal passed, then finishes; stands in for qa_bridge.py. */
    private static final String ECHO_BRIDGE = String.join("\n",
            "import json, sys",
            "print(json.dumps({'type': 'log', 'message': 'bridge ' + ' '.join(sys.argv[1:])}), flush=True)",
            "print(json.dumps({'type': 'result', 'status': 'PASSED', 'counts': {'records': 5, 'checks': 1, 'passed': 1, 'failed': 0, 'warnings': 0}}), flush=True)");

    /** A full-pipeline run whose SOT passed and whose loading then stopped, as when the database proxy is down. */
    private Path stoppedRun(String id, String mode, String status, String pushStatus, String error, boolean savedSot) throws Exception {
        Path dir = temporary.resolve("runtime").resolve(id);
        Files.createDirectories(dir.resolve("artifacts"));
        Files.createDirectories(dir.resolve("input"));
        Files.createDirectories(dir.resolve("review"));
        Files.writeString(dir.resolve("input/watch.json"), "[{\"ID\":\"one\",\"asset_type\":\"Watch\"}]");
        Files.writeString(dir.resolve("review/index.json"), "{}");
        if (savedSot) Files.writeString(dir.resolve("artifacts/sot_gate.json"), "{\"format\":1}");
        var state = new ObjectMapper().createObjectNode().put("id", id).put("filename", "watch.json").put("mode", mode).put("asset", "watch")
                .put("status", status).put("startedAt", "2026-12-21T11:57:05Z").put("completedAt", "2026-12-21T12:13:54Z").put("limit", 5);
        if (error != null) state.put("error", error);
        state.putObject("counts").put("records", 5).put("checks", 0).put("passed", 0).put("failed", 0).put("warnings", 0);
        var stages = state.putArray("stages");
        stages.addObject().put("id", "validation").put("label", "JSON file validation").put("status", "PASSED").put("message", "5 expected records");
        stages.addObject().put("id", "sot").put("label", "SOT validation").put("status", "WARNING").put("message", "8873 warnings");
        stages.addObject().put("id", "push").put("label", "Pushing data to DB").put("status", pushStatus);
        stages.addObject().put("id", "qa").put("label", "Automated Database QA").put("status", "SKIPPED");
        stages.addObject().put("id", "reports").put("label", "CSV report generation").put("status", "PASSED");
        state.putArray("logs");
        new ObjectMapper().writeValue(dir.resolve("run.json").toFile(), state);
        return dir;
    }

    private static List<String> stageStatuses(com.fasterxml.jackson.databind.JsonNode run) {
        List<String> statuses = new java.util.ArrayList<>();
        run.path("stages").forEach(stage -> statuses.add(stage.path("status").asText()));
        return statuses;
    }

    @Test void resumesAStoppedRunInPlaceFromTheStageThatStoppedAndKeepsItsSotResult() throws Exception {
        Path dir = stoppedRun("RUN-STOP", "check", "FAILED", "FAILED", "Database connection is not ready.", true);
        var previousState = (com.fasterxml.jackson.databind.node.ObjectNode) new ObjectMapper().readTree(dir.resolve("run.json").toFile());
        previousState.put("lastProgressAt", "2026-12-21T12:12:00Z").put("lastEventAt", "2026-12-21T12:12:01Z");
        previousState.putObject("progress").put("stage", "push").put("processed", 4).put("total", 5);
        new ObjectMapper().writeValue(dir.resolve("run.json").toFile(), previousState);
        try (var close = new ServiceCloser(service(ECHO_BRIDGE))) {
            QaService qa = close.value;
            var details = qa.runDetails("RUN-STOP");
            assertTrue(details.path("resume").path("available").asBoolean());
            assertEquals("push", details.path("resume").path("stage").asText());
            assertEquals("Pushing data to DB", details.path("resume").path("label").asText());
            assertFalse(qa.getRun("RUN-STOP").has("resume"), "resume options are computed for Run Details, never stored");

            var resumed = qa.resume("RUN-STOP");
            assertEquals("RUN-STOP", resumed.path("id").asText());
            assertEquals("QUEUED", resumed.path("status").asText());
            assertFalse(resumed.has("progress")); assertFalse(resumed.has("lastProgressAt")); assertFalse(resumed.has("lastEventAt"));
            assertFalse(resumed.has("error"));
            assertFalse(resumed.has("completedAt"));
            assertEquals(List.of("PENDING", "WARNING", "PENDING", "PENDING", "PENDING"), stageStatuses(resumed));
            assertEquals("8873 warnings", resumed.path("stages").get(1).path("message").asText());
            var previous = resumed.path("resumes").get(0);
            assertEquals("push", previous.path("stage").asText());
            assertEquals("Database connection is not ready.", previous.path("previousError").asText());
            assertEquals("2026-12-21T12:13:54Z", previous.path("previousCompletedAt").asText());
            assertFalse(Files.exists(dir.resolve("review/index.json")), "a review of the stopped attempt is rebuilt from the new results");
            assertEquals(HttpStatus.CONFLICT, assertThrows(ResponseStatusException.class, () -> qa.resume("RUN-STOP")).getStatusCode());

            for (int wait = 0; wait < 300 && !qa.health().path("activeRun").isNull(); wait++) Thread.sleep(100);
            var finished = qa.getRun("RUN-STOP");
            assertEquals("PASSED", finished.path("status").asText());
            assertEquals(1, qa.listRuns().size(), "resuming continues the same run");
            String logs = finished.path("logs").toString();
            assertTrue(logs.contains("--resume-from push"), logs);
            assertTrue(logs.contains("--limit 5"), logs);
            assertFalse(qa.runDetails("RUN-STOP").has("resume"));
        }
        assertEquals("PASSED", new ObjectMapper().readTree(dir.resolve("run.json").toFile()).path("status").asText());
    }

    @Test void resumeIsOfferedOnlyWhenAStoppedRunHasAFinishedSotResultToKeep() throws Exception {
        stoppedRun("RUN-LOADED", "check", "FAILED", "PASSED", "QA connection dropped.", true);
        stoppedRun("RUN-CANCEL", "check", "CANCELLED", "CANCELLED", null, true);
        stoppedRun("RUN-LOCAL", "input", "FAILED", "SKIPPED", "Validator crashed.", true);
        stoppedRun("RUN-OLD", "check", "FAILED", "FAILED", "Database connection is not ready.", false);
        stoppedRun("RUN-DIRECT", "load", "FAILED", "FAILED", "OperationalError: connection refused", true);
        stoppedRun("RUN-FINDINGS", "check", "FAILED", "PASSED", null, true);
        Files.writeString(stoppedRun("RUN-EDITED", "check", "FAILED", "FAILED", "Database connection is not ready.", true).resolve("review/draft.json"), "{}");
        try (var close = new ServiceCloser(service())) {
            QaService qa = close.value;
            assertEquals("qa", qa.runDetails("RUN-LOADED").path("resume").path("stage").asText(), "loading finished, so it is not repeated");
            assertEquals("push", qa.runDetails("RUN-CANCEL").path("resume").path("stage").asText());
            assertFalse(qa.runDetails("RUN-LOCAL").path("resume").path("available").asBoolean());
            assertEquals(HttpStatus.CONFLICT, assertThrows(ResponseStatusException.class, () -> qa.resume("RUN-LOCAL")).getStatusCode());
            assertEquals("qa", qa.runDetails("RUN-FINDINGS").path("resume").path("stage").asText(), "failed checks can be retried without repeating loading");
            for (var expected : java.util.Map.of("RUN-OLD", "no reusable SOT result", "RUN-DIRECT", "Direct loading", "RUN-EDITED", "saved corrections").entrySet()) {
                var resume = qa.runDetails(expected.getKey()).path("resume");
                assertFalse(resume.path("available").asBoolean(true), expected.getKey());
                assertTrue(resume.path("reason").asText().contains(expected.getValue()), resume.toString());
                var refused = assertThrows(ResponseStatusException.class, () -> qa.resume(expected.getKey()));
                assertEquals(HttpStatus.CONFLICT, refused.getStatusCode());
                assertEquals("FAILED", qa.getRun(expected.getKey()).path("status").asText());
            }
            assertTrue(qa.health().path("activeRun").isNull());
        }
    }

    @Test void completedQaFailuresResumeInPlaceAndExposeTheSameCheckpointToQaReview() throws Exception {
        Path dir = stoppedRun("RUN-FINDINGS", "check", "FAILED", "PASSED", null, true);
        ObjectMapper mapper = new ObjectMapper();
        var state = (com.fasterxml.jackson.databind.node.ObjectNode) mapper.readTree(dir.resolve("run.json").toFile());
        ((com.fasterxml.jackson.databind.node.ObjectNode) state.path("stages").get(3)).put("status", "FAILED").put("message", "266 checks; 10 failed or unverified");
        state.putObject("counts").put("records", 5).put("checks", 266).put("passed", 256).put("failed", 10);
        mapper.writeValue(dir.resolve("run.json").toFile(), state);
        try (var close = new ServiceCloser(service(ECHO_BRIDGE))) {
            QaService qa = close.value;
            var details = qa.runDetails("RUN-FINDINGS");
            assertFalse(details.has("error"));
            assertTrue(details.path("resume").path("available").asBoolean());
            assertEquals("qa", details.path("resume").path("stage").asText());
            assertEquals(details.path("resume"), qa.listRuns().get(0).path("resume"), "QA Review receives the resume options from the run list");
            var resumed = qa.resume("RUN-FINDINGS");
            assertEquals(List.of("PENDING", "WARNING", "PASSED", "PENDING", "PENDING"), stageStatuses(resumed));
            assertEquals("qa", resumed.path("resumes").get(0).path("stage").asText());
            assertFalse(resumed.path("resumes").get(0).has("previousError"));
            for (int wait = 0; wait < 300 && !qa.health().path("activeRun").isNull(); wait++) Thread.sleep(100);
            assertEquals("PASSED", qa.getRun("RUN-FINDINGS").path("status").asText());
            assertTrue(qa.getRun("RUN-FINDINGS").path("logs").toString().contains("--resume-from qa"));
            assertEquals(1, qa.listRuns().size());
        }
    }

    @Test void existingFilesComeFromTheSourceBucketAndOnlyAdminsMayUseThem() throws Exception {
        var previous = org.springframework.security.core.context.SecurityContextHolder.getContext();
        String records = "[{\"ID\":\"a1\",\"asset_type\":\"Artwork\",\"artwork_title\":\"Dusk\"}]";
        try (var fake = new FakeSourceBucket(); var close = new ServiceCloser(service())) {
            fake.add("Artwork/Final_Dataset/sot_adjusted_artwork_remapped.json", records, 17).add("Benchmarks/Final_Dataset/other.json", "[]", 2);
            QaService qa = close.value;
            qa.setSourceBucket(fake.client(false));
            try {
                signIn("analyst@example.test", "ROLE_QA");
                assertTrue(qa.sources("input").isEmpty(), "The shared catalog has no owner, so QA users never see it");
                var denied = assertThrows(ResponseStatusException.class, () -> qa.create("input", "all", "any-id", null, null, false));
                assertEquals(HttpStatus.BAD_REQUEST, denied.getStatusCode());
                assertTrue(fake.requests.isEmpty(), "QA requests never reach the bucket");

                signIn("operator@example.test", "ROLE_ADMIN");
                var files = qa.sources("check");
                assertEquals(1, files.size(), "Only <Asset>/Final_Dataset files of known asset types");
                var file = files.get(0);
                String uri = "gs://example-data/Artwork/Final_Dataset/sot_adjusted_artwork_remapped.json";
                assertEquals("sot_adjusted_artwork_remapped.json", file.path("name").asText());
                assertEquals("artwork", file.path("asset").asText());
                assertEquals(uri, file.path("uri").asText());
                assertEquals(records.length(), file.path("bytes").asLong());

                var preview = qa.previewListings("input", file.path("id").asText(), null);
                assertEquals(1, preview.path("totalRecords").asInt());
                assertEquals(uri, preview.path("sourceUri").asText());

                var run = qa.create("input", "all", file.path("id").asText(), null, null, false);
                assertEquals(uri, run.path("sourceUri").asText());
                assertEquals("sot_adjusted_artwork_remapped.json", run.path("filename").asText());
                assertEquals(records, Files.readString(temporary.resolve("runtime").resolve(run.path("id").asText()).resolve("input/sot_adjusted_artwork_remapped.json")),
                        "The run keeps its own unchanged copy of the bucket file");
                assertEquals(records.length(), run.path("fileBytes").asLong());
                awaitIdle(qa);

                var selected = qa.create("input", "all", null, null, null, false, preview.path("previewId").asText(), "[1]");
                assertEquals(uri, selected.path("sourceUri").asText(), "A listing preview carries the bucket source into the run");
                awaitIdle(qa);

                fake.items.clear();
                var removed = assertThrows(ResponseStatusException.class, () -> qa.create("input", "all", file.path("id").asText(), null, null, false));
                assertTrue(removed.getReason().contains("unavailable"), removed.getReason());
            } finally { org.springframework.security.core.context.SecurityContextHolder.setContext(previous); }
        }
    }

    /**
     * Stands in for qa_bridge.py: SOT fails for a record marked "bad" and otherwise passes with warnings, the file's
     * asset types are reported as the real bridge does, and Full pipeline and Load only runs load every selected record
     * unless one is marked "offline", which stops the push as an unreachable database would. Load only checks no SOT.
     */
    private static final String PENDING_BRIDGE = String.join("\n",
            "import collections, json, sys",
            "args = sys.argv; mode = args[args.index('--mode') + 1]",
            "records = json.load(open(args[args.index('--file') + 1], encoding='utf-8'))",
            "def emit(**event): print(json.dumps(event), flush=True)",
            "emit(type='stage', name='validation', status='PASSED', message='JSON source selected')",
            "if mode != 'load' and any(r.get('bad') for r in records):",
            "    emit(type='stage', name='sot', status='FAILED', message='1 SOT findings')",
            "    emit(type='result', status='FAILED', counts={'records': len(records), 'checks': 1, 'passed': 0, 'failed': 1, 'warnings': 0}); sys.exit(0)",
            "if mode != 'load':",
            "    emit(type='stage', name='sot', status='WARNING', message='2 warnings')",
            "    emit(type='assets', counts=collections.Counter(str(r.get('asset_type', '')).lower() or 'unknown' for r in records))",
            "if mode in ('check', 'load') and any(r.get('offline') for r in records):",
            "    emit(type='stage', name='push', status='FAILED', message='connection refused')",
            "    emit(type='result', status='FAILED', error='Database loading failed', counts={'records': len(records), 'checks': 1, 'passed': 0, 'failed': 0, 'warnings': 2}); sys.exit(0)",
            "if mode in ('check', 'load'): emit(type='stage', name='push', status='PASSED', message='loaded')",
            "if mode != 'load': emit(type='stage', name='qa', status='PASSED', message='checked')",
            "emit(type='stage', name='reports', status='PASSED', message='written')",
            "emit(type='result', status='PASSED' if mode == 'load' else 'WARNING', counts={'records': len(records), 'checks': 1, 'passed': 1, 'failed': 0, 'warnings': 2})");

    @Test void aPassedFileGoesToItsAssetPendingFolderNotifiesAdminsAndIsMarkedLoadedOnceLoaded() throws Exception {
        var previous = org.springframework.security.core.context.SecurityContextHolder.getContext();
        String artwork = "[{\"ID\":\"a1\",\"asset_type\":\"Artwork\"},{\"ID\":\"a2\",\"asset_type\":\"Artwork\"}]";
        try (var fake = new FakeSourceBucket(); var close = new ServiceCloser(service(PENDING_BRIDGE))) {
            QaService qa = close.value;
            qa.setSourceBucket(fake.client(false));
            try {
                signIn("analyst@example.test", "ROLE_QA");
                String first = qa.create("input", "all", null, new MockMultipartFile("file", "artworks.json", "application/json", artwork.getBytes()), null, false).path("id").asText();
                awaitIdle(qa);
                var offer = qa.runDetails(first).path("sendOffer");
                assertTrue(offer.path("available").asBoolean(), offer.toString());
                assertEquals("Pending", offer.path("target").asText(), "SOT & JSON QA loads nothing, so the file waits in Pending");
                assertEquals("gs://example-data/Artwork/Pending/", offer.path("folder").asText());

                var sent = qa.sendToPending(first);
                String uri = "gs://example-data/Artwork/Pending/artworks.json";
                assertEquals(uri, sent.path("pending").path("uri").asText());
                assertEquals("analyst@example.test", sent.path("pending").path("sentBy").asText());
                assertEquals("WARNING", sent.path("pending").path("sotStatus").asText(), "SOT warnings do not block, as for loading");
                assertEquals(2, sent.path("pending").path("records").asInt());
                assertFalse(sent.has("sendOffer"), "A sent file is not offered again");
                assertEquals(artwork, new String(fake.item("Artwork/Pending/artworks.json").orElseThrow().body()), "The run's unchanged copy is sent");
                var again = assertThrows(ResponseStatusException.class, () -> qa.sendToPending(first));
                assertEquals(HttpStatus.CONFLICT, again.getStatusCode());

                // The same name from another run is kept beside the first, never over it.
                String second = qa.create("input", "artwork", null, new MockMultipartFile("file", "artworks.json", "application/json", artwork.getBytes()), null, false).path("id").asText();
                awaitIdle(qa);
                assertEquals("gs://example-data/Artwork/Pending/artworks_" + second + ".json", qa.sendToPending(second).path("pending").path("uri").asText());

                String mixed = qa.create("input", "all", null, new MockMultipartFile("file", "mixed.json", "application/json",
                        "[{\"ID\":\"a\",\"asset_type\":\"Artwork\"},{\"ID\":\"w\",\"asset_type\":\"Watch\"}]".getBytes()), null, false).path("id").asText();
                awaitIdle(qa);
                var split = qa.runDetails(mixed).path("sendOffer");
                assertFalse(split.path("available").asBoolean());
                assertTrue(split.path("reason").asText().contains("artwork, watch"), split.toString());
                assertEquals(HttpStatus.CONFLICT, assertThrows(ResponseStatusException.class, () -> qa.sendToPending(mixed)).getStatusCode());

                String failed = qa.create("input", "all", null, new MockMultipartFile("file", "bad.json", "application/json",
                        "[{\"ID\":\"b\",\"asset_type\":\"Artwork\",\"bad\":true}]".getBytes()), null, false).path("id").asText();
                awaitIdle(qa);
                assertFalse(qa.runDetails(failed).has("sendOffer"), "A file that failed SOT is never offered");
                assertThrows(ResponseStatusException.class, () -> qa.sendToPending(failed));
                assertEquals(HttpStatus.FORBIDDEN, assertThrows(ResponseStatusException.class, qa::pendingNotices).getStatusCode());

                signIn("operator@example.test", "ROLE_ADMIN");
                var notices = qa.pendingNotices();
                assertEquals(2, notices.path("unread").asInt());
                assertEquals(List.of(second, first), List.of(notices.path("items").get(0).path("runId").asText(), notices.path("items").get(1).path("runId").asText()), "Newest first");
                assertEquals(0, qa.markPendingNoticesRead().path("unread").asInt());
                assertEquals(2, qa.pendingNotices().path("items").size(), "Reading the notices does not take files off the ready list");

                var pending = qa.sources("check", "pending");
                assertEquals(List.of("artworks.json", "artworks_" + second + ".json"), List.of(pending.get(0).path("name").asText(), pending.get(1).path("name").asText()));
                assertEquals("READY", pending.get(0).path("sent").path("status").asText());
                assertEquals("analyst@example.test", pending.get(0).path("sent").path("sentBy").asText());
                assertTrue(pending.get(0).path("id").asText().startsWith(QaService.PENDING_SOURCE));
                assertTrue(qa.sources("check", "final").isEmpty(), "Final_Dataset is listed separately");

                // A partial load leaves the file ready; loading the whole file takes it off the list.
                var partial = qa.create("check", "artwork", pending.get(1).path("id").asText(), null, 1, false);
                awaitIdle(qa);
                assertEquals("gs://example-data/Artwork/Pending/artworks_" + second + ".json", partial.path("sourceUri").asText());
                var load = qa.create("check", "artwork", pending.get(0).path("id").asText(), null, null, false);
                assertEquals(uri, load.path("sourceUri").asText());
                awaitIdle(qa);
                var ready = qa.pendingNotices().path("items");
                assertEquals(1, ready.size());
                assertEquals(second, ready.get(0).path("runId").asText());
                var loaded = qa.sources("check", "pending").get(0).path("sent");
                assertEquals("LOADED", loaded.path("status").asText());
                assertEquals(load.path("id").asText(), loaded.path("loadedRunId").asText());
                assertEquals("operator@example.test", loaded.path("loadedBy").asText());
                assertTrue(fake.item("Artwork/Pending/artworks.json").isPresent(), "A loaded file stays in Pending");

                // The partial load is not offered anywhere: the file is already in Pending, still to push.
                var partialOffer = qa.runDetails(partial.path("id").asText()).path("sendOffer");
                assertFalse(partialOffer.path("available").asBoolean(), partialOffer.toString());
                assertEquals("Pending", partialOffer.path("target").asText());
                // The run that loaded every record moves the file to Final_Dataset, with the files already in the database.
                String loadId = load.path("id").asText();
                var toFinal = qa.runDetails(loadId).path("sendOffer");
                assertEquals("Final_Dataset", toFinal.path("target").asText(), toFinal.toString());
                assertEquals("gs://example-data/Artwork/Final_Dataset/", toFinal.path("folder").asText());
                assertTrue(toFinal.path("fromPending").asBoolean());
                var finalCopy = qa.sendToFinalDataset(loadId).path("finalDataset");
                assertEquals("gs://example-data/Artwork/Final_Dataset/artworks.json", finalCopy.path("uri").asText());
                assertEquals("LOADED", finalCopy.path("status").asText());
                assertEquals(artwork, new String(fake.item("Artwork/Final_Dataset/artworks.json").orElseThrow().body()));
                assertTrue(fake.item("Artwork/Pending/artworks.json").isEmpty(), "Moved: the Pending copy is removed");
                assertTrue(fake.item("Artwork/Pending/artworks_" + second + ".json").isPresent(), "Only the file this run loaded");
                var moved = qa.getRun(loadId).path("pendingCopy");
                assertEquals("REMOVED", moved.path("status").asText(), moved.toString());
                assertEquals(uri, moved.path("uri").asText());
                assertEquals(uri, qa.getRun(loadId).path("finalDataset").path("movedFrom").asText());
                assertFalse(qa.runDetails(loadId).has("sendOffer"), "Nothing is left to move");
                assertEquals(List.of("artworks_" + second + ".json"), qa.sources("check", "pending").stream().map(source -> source.path("name").asText()).toList());
                assertEquals(loadId, qa.sources("check", "final").get(0).path("sent").path("runId").asText());
                assertEquals(1, qa.pendingNotices().path("items").size(), "Final_Dataset files never reach the admins' ready list");
            } finally { org.springframework.security.core.context.SecurityContextHolder.setContext(previous); }
        }
    }

    @Test void aMovedFileWhoseNameIsTakenInFinalDatasetIsAddedUnderTheRunsNameEvenWithTheSameBytes() throws Exception {
        var previous = org.springframework.security.core.context.SecurityContextHolder.getContext();
        String cards = "[{\"ID\":\"c1\",\"asset_type\":\"Card\"}]";
        try (var fake = new FakeSourceBucket(); var close = new ServiceCloser(service(PENDING_BRIDGE))) {
            fake.add("Card/Pending/dup.json", cards, 7).add("Card/Final_Dataset/dup.json", cards, 8);
            QaService qa = close.value;
            qa.setSourceBucket(fake.client(true));
            try {
                signIn("operator@example.test", "ROLE_ADMIN");
                String sourceId = qa.sources("check", "pending").stream().filter(s -> s.path("name").asText().equals("dup.json")).findFirst().orElseThrow().path("id").asText();
                String run = qa.create("check", "card", sourceId, null, null, false).path("id").asText();
                awaitIdle(qa);
                var moved = qa.sendToFinalDataset(run);
                // Each push shows as its own file: the one already there is kept as it is, this run's copy goes beside it.
                assertEquals("gs://example-data/Card/Final_Dataset/dup_" + run + ".json", moved.path("finalDataset").path("uri").asText());
                assertEquals(8, fake.item("Card/Final_Dataset/dup.json").orElseThrow().generation());
                assertEquals(cards, new String(fake.item("Card/Final_Dataset/dup_" + run + ".json").orElseThrow().body()));
                assertEquals("REMOVED", moved.path("pendingCopy").path("status").asText());
                assertTrue(fake.item("Card/Pending/dup.json").isEmpty());
            } finally { org.springframework.security.core.context.SecurityContextHolder.setContext(previous); }
        }
    }

    @Test void aMoveLeftUnfinishedOnAFileThatWasAlreadyInFinalDatasetAddsTheRunsOwnCopy() throws Exception {
        var previous = org.springframework.security.core.context.SecurityContextHolder.getContext();
        String cards = "[{\"ID\":\"c1\",\"asset_type\":\"Card\"}]";
        try (var fake = new FakeSourceBucket()) {
            fake.add("Card/Pending/dup.json", cards, 7).add("Card/Final_Dataset/dup.json", cards, 8);
            String run;
            try (var close = new ServiceCloser(service(PENDING_BRIDGE))) {
                QaService qa = close.value;
                qa.setSourceBucket(fake.client(true));
                signIn("operator@example.test", "ROLE_ADMIN");
                String sourceId = qa.sources("check", "pending").stream().filter(s -> s.path("name").asText().equals("dup.json")).findFirst().orElseThrow().path("id").asText();
                run = qa.create("check", "card", sourceId, null, null, false).path("id").asText();
                awaitIdle(qa);
            }
            // As the Dec 28 release recorded it: the identical file already there was used, then the removal was refused.
            Path state = temporary.resolve("runtime").resolve(run).resolve("run.json");
            var mapper = new ObjectMapper();
            var saved = (com.fasterxml.jackson.databind.node.ObjectNode) mapper.readTree(state.toFile());
            saved.putObject("finalDataset").put("uri", "gs://example-data/Card/Final_Dataset/dup.json").put("generation", 8).put("status", "LOADED").put("alreadyThere", true);
            Files.writeString(state, mapper.writeValueAsString(saved));
            try (var close = new ServiceCloser(service(PENDING_BRIDGE))) {
                QaService qa = close.value;
                qa.setSourceBucket(fake.client(true));
                signIn("operator@example.test", "ROLE_ADMIN");
                var offer = qa.runDetails(run).path("sendOffer");
                assertTrue(offer.path("fromPending").asBoolean(), offer.toString());
                assertFalse(offer.has("finalUri"), "The file already there is not this run's copy");
                var moved = qa.sendToFinalDataset(run);
                assertEquals("gs://example-data/Card/Final_Dataset/dup_" + run + ".json", moved.path("finalDataset").path("uri").asText());
                assertFalse(moved.path("finalDataset").has("alreadyThere"));
                assertEquals(8, fake.item("Card/Final_Dataset/dup.json").orElseThrow().generation());
                assertEquals("REMOVED", moved.path("pendingCopy").path("status").asText());
            } finally { org.springframework.security.core.context.SecurityContextHolder.setContext(previous); }
        }
    }

    @Test void aReadyFileRemovedOrReplacedInTheBucketLeavesTheAdminsList() throws Exception {
        var previous = org.springframework.security.core.context.SecurityContextHolder.getContext();
        String artwork = "[{\"ID\":\"a1\",\"asset_type\":\"Artwork\"}]";
        try (var fake = new FakeSourceBucket(); var close = new ServiceCloser(service(PENDING_BRIDGE))) {
            QaService qa = close.value;
            qa.setSourceBucket(fake.client(false));
            try {
                signIn("analyst@example.test", "ROLE_QA");
                List<String> runs = new java.util.ArrayList<>();
                for (String name : List.of("removed.json", "replaced.json", "kept.json")) {
                    runs.add(qa.create("input", "artwork", null, new MockMultipartFile("file", name, "application/json", artwork.getBytes()), null, false).path("id").asText());
                    awaitIdle(qa);
                    qa.sendToPending(runs.get(runs.size() - 1));
                }

                signIn("operator@example.test", "ROLE_ADMIN");
                fake.status = 403;
                assertEquals(3, qa.pendingNotices().path("items").size(), "When the bucket cannot be reached, the list stays as it was");
                fake.status = 200;
                fake.items.removeIf(item -> item.name().equals("Artwork/Pending/removed.json"));
                fake.items.removeIf(item -> item.name().equals("Artwork/Pending/replaced.json"));
                fake.add("Artwork/Pending/replaced.json", "[]", 5);
                assertEquals(3, qa.pendingNotices().path("items").size(), "Each file is looked up at most once a minute");

                // The Pending listing shows both changes at once.
                var listed = qa.sources("check", "pending");
                assertEquals(List.of("kept.json", "replaced.json"), listed.stream().map(source -> source.path("name").asText()).toList());
                assertFalse(listed.get(1).has("sent"), "The replacement is not the file the portal sent");
                var notices = qa.pendingNotices();
                assertEquals(List.of(runs.get(2)), notices.path("items").findValuesAsText("runId"));
                assertEquals(1, notices.path("unread").asInt());
                var removed = qa.runDetails(runs.get(0)).path("pending");
                assertEquals("GONE", removed.path("status").asText(), removed.toString());
                assertEquals("removed", removed.path("goneReason").asText());
                assertFalse(removed.path("goneAt").asText().isEmpty());
                assertEquals("replaced", qa.runDetails(runs.get(1)).path("pending").path("goneReason").asText());
                assertEquals("READY", qa.runDetails(runs.get(2)).path("pending").path("status").asText());

                // Without a listing, the bell's own lookup finds a file gone since it was sent.
                signIn("analyst@example.test", "ROLE_QA");
                String late = qa.create("input", "artwork", null, new MockMultipartFile("file", "late.json", "application/json", artwork.getBytes()), null, false).path("id").asText();
                awaitIdle(qa);
                qa.sendToPending(late);
                fake.items.removeIf(item -> item.name().equals("Artwork/Pending/late.json"));
                signIn("operator@example.test", "ROLE_ADMIN");
                assertEquals(List.of(runs.get(2)), qa.pendingNotices().path("items").findValuesAsText("runId"));
                assertEquals("GONE", qa.runDetails(late).path("pending").path("status").asText());
            } finally { org.springframework.security.core.context.SecurityContextHolder.setContext(previous); }
        }
    }

    @Test void aRunThatLoadedEveryRecordOffersFinalDatasetAndOneThatDidNotOffersPending() throws Exception {
        var previous = org.springframework.security.core.context.SecurityContextHolder.getContext();
        String watches = "[{\"ID\":\"w1\",\"asset_type\":\"Watch\"},{\"ID\":\"w2\",\"asset_type\":\"watch\"}]";
        try (var fake = new FakeSourceBucket(); var close = new ServiceCloser(service(PENDING_BRIDGE))) {
            QaService qa = close.value;
            qa.setSourceBucket(fake.client(false));
            try {
                signIn("operator@example.test", "ROLE_ADMIN");
                String loaded = qa.create("check", "all", null, new MockMultipartFile("file", "watches.json", "application/json", watches.getBytes()), null, false).path("id").asText();
                awaitIdle(qa);
                var offer = qa.runDetails(loaded).path("sendOffer");
                assertTrue(offer.path("available").asBoolean(), offer.toString());
                assertEquals("Final_Dataset", offer.path("target").asText(), "Every record is in the database");
                assertEquals("gs://example-data/Watch/Final_Dataset/", offer.path("folder").asText());
                assertFalse(offer.has("fromPending"));
                assertEquals(HttpStatus.CONFLICT, assertThrows(ResponseStatusException.class, () -> qa.sendToPending(loaded)).getStatusCode(), "Pending is for files still to push");
                var sent = qa.sendToFinalDataset(loaded).path("finalDataset");
                assertEquals("gs://example-data/Watch/Final_Dataset/watches.json", sent.path("uri").asText());
                assertEquals("LOADED", sent.path("status").asText());
                assertEquals(loaded, sent.path("loadedRunId").asText());
                assertEquals(2, sent.path("records").asInt());
                assertFalse(sent.has("sotRunId"), "This run checked SOT itself");
                assertEquals(watches, new String(fake.item("Watch/Final_Dataset/watches.json").orElseThrow().body()), "The run's unchanged copy is sent");
                assertTrue(fake.item("Watch/Pending/watches.json").isEmpty(), "Nothing goes to Pending");
                assertEquals(0, qa.pendingNotices().path("items").size(), "Admins are not asked to push a file that is already loaded");
                assertEquals(0, qa.pendingNotices().path("unread").asInt());
                assertFalse(qa.runDetails(loaded).has("sendOffer"), "A sent file is not offered again");
                assertEquals(HttpStatus.CONFLICT, assertThrows(ResponseStatusException.class, () -> qa.sendToFinalDataset(loaded)).getStatusCode());

                // A run of a Final_Dataset file is not offered anywhere: the file is already there.
                String fromFinal = qa.create("check", "watch", qa.sources("check", "final").get(0).path("id").asText(), null, null, false).path("id").asText();
                awaitIdle(qa);
                var there = qa.runDetails(fromFinal).path("sendOffer");
                assertFalse(there.path("available").asBoolean(), there.toString());
                assertTrue(there.path("reason").asText().contains("Final_Dataset"), there.toString());

                // SOT passed but the push stopped: the file waits in Pending for an admin.
                String stopped = qa.create("check", "all", null, new MockMultipartFile("file", "offline.json", "application/json",
                        "[{\"ID\":\"w3\",\"asset_type\":\"Watch\",\"offline\":true}]".getBytes()), null, false).path("id").asText();
                awaitIdle(qa);
                assertEquals("FAILED", qa.getRun(stopped).path("status").asText());
                var waiting = qa.runDetails(stopped).path("sendOffer");
                assertTrue(waiting.path("available").asBoolean(), waiting.toString());
                assertEquals("Pending", waiting.path("target").asText());
                assertEquals(HttpStatus.CONFLICT, assertThrows(ResponseStatusException.class, () -> qa.sendToFinalDataset(stopped)).getStatusCode());
                assertEquals("READY", qa.sendToPending(stopped).path("pending").path("status").asText());
                assertEquals(1, qa.pendingNotices().path("unread").asInt());

                // A listing limit loads part of the file, so it goes to Pending; a Load only run of that Pending file loads the rest.
                String limited = qa.create("check", "all", null, new MockMultipartFile("file", "limited.json", "application/json", watches.getBytes()), 1, false).path("id").asText();
                awaitIdle(qa);
                assertEquals("Pending", qa.runDetails(limited).path("sendOffer").path("target").asText());
                qa.sendToPending(limited);
                String limitedSource = qa.sources("load", "pending").stream().filter(source -> source.path("name").asText().equals("limited.json")).findFirst().orElseThrow().path("id").asText();
                String loadOnly = qa.create("load", "watch", limitedSource, null, null, false).path("id").asText();
                awaitIdle(qa);
                var finish = qa.runDetails(loadOnly).path("sendOffer");
                assertEquals("Final_Dataset", finish.path("target").asText(), finish.toString());
                assertTrue(finish.path("fromPending").asBoolean());
                var finalEntry = qa.sendToFinalDataset(loadOnly).path("finalDataset");
                assertEquals("gs://example-data/Watch/Final_Dataset/limited.json", finalEntry.path("uri").asText());
                assertEquals(limited, finalEntry.path("sotRunId").asText(), "Load only relies on the SOT check of the run that sent the file to Pending");
                assertEquals("WARNING", finalEntry.path("sotStatus").asText());
                assertEquals(2, finalEntry.path("records").asInt());
                assertTrue(fake.item("Watch/Pending/limited.json").isEmpty(), "Moved: the Pending copy is removed");
                assertTrue(qa.sources("load", "pending").stream().noneMatch(source -> source.path("name").asText().equals("limited.json")));

                // Load only checks no SOT rules, so an upload is never offered, and neither is a Pending file whose bytes changed.
                String upload = qa.create("load", "all", null, new MockMultipartFile("file", "load.json", "application/json", watches.getBytes()), null, false).path("id").asText();
                awaitIdle(qa);
                assertFalse(qa.runDetails(upload).has("sendOffer"));
                String later = qa.create("check", "all", null, new MockMultipartFile("file", "later.json", "application/json", watches.getBytes()), 1, false).path("id").asText();
                awaitIdle(qa);
                qa.sendToPending(later);
                fake.items.removeIf(item -> item.name().equals("Watch/Pending/later.json"));
                fake.add("Watch/Pending/later.json", "[{\"ID\":\"w9\",\"asset_type\":\"Watch\"}]", 4242);
                String changedSource = qa.sources("load", "pending").stream().filter(source -> source.path("name").asText().equals("later.json")).findFirst().orElseThrow().path("id").asText();
                String changed = qa.create("load", "watch", changedSource, null, null, false).path("id").asText();
                awaitIdle(qa);
                var refused = qa.runDetails(changed).path("sendOffer");
                assertFalse(refused.path("available").asBoolean(), refused.toString());
                assertTrue(refused.path("reason").asText().contains("changed since " + later), refused.toString());
                // Other bytes do not mark the sent file as loaded; the file that replaced it takes it off the admins' list.
                var laterEntry = qa.runDetails(later).path("pending");
                assertEquals("GONE", laterEntry.path("status").asText(), laterEntry.toString());
                assertEquals("replaced", laterEntry.path("goneReason").asText());
                assertFalse(qa.pendingNotices().path("items").findValuesAsText("runId").contains(later));
                assertTrue(qa.getRun(changed).path("logs").toString().contains("not marked as loaded"), qa.getRun(changed).path("logs").toString());
            } finally { org.springframework.security.core.context.SecurityContextHolder.setContext(previous); }
        }
    }

    @Test void aLoadOnlyRunOfAPendingFileTakesItsSotResultAndAcceptedFindingsToFinalDataset() throws Exception {
        var previous = org.springframework.security.core.context.SecurityContextHolder.getContext();
        String jets = "[{\"ID\":\"j1\",\"asset_type\":\"Jet\"}]";
        byte[] bytes = jets.getBytes(java.nio.charset.StandardCharsets.UTF_8);
        String sha = java.util.HexFormat.of().formatHex(java.security.MessageDigest.getInstance("SHA-256").digest(bytes));
        // As a SOT & JSON QA run leaves a file that passed SOT only through 3 accepted finding groups: in Pending, with its decisions.
        Path pending = temporary.resolve("runtime/pending");
        Files.createDirectories(pending.resolve("accepted"));
        Files.writeString(pending.resolve("accepted/RUN-SENDER1.json"), "{\"ignored\":[]}");
        Files.writeString(pending.resolve("files.json"), new ObjectMapper().writeValueAsString(java.util.Map.of("format", 1, "readAt", java.util.Map.of(),
                "entries", List.of(java.util.Map.ofEntries(java.util.Map.entry("uri", "gs://example-data/Jet/Pending/jets.json"), java.util.Map.entry("name", "jets.json"),
                        java.util.Map.entry("asset", "jet"), java.util.Map.entry("bytes", bytes.length), java.util.Map.entry("generation", 5), java.util.Map.entry("records", 1),
                        java.util.Map.entry("runId", "RUN-SENDER1"), java.util.Map.entry("fileSha256", sha), java.util.Map.entry("sentBy", "analyst@example.test"),
                        java.util.Map.entry("sentAt", "2026-12-24T10:00:00Z"), java.util.Map.entry("sotStatus", "PASSED"), java.util.Map.entry("status", "READY"),
                        java.util.Map.entry("acceptedFindings", java.util.Map.of("groups", 3, "runId", "RUN-SENDER1")))))));
        try (var fake = new FakeSourceBucket(); var close = new ServiceCloser(service(PENDING_BRIDGE))) {
            fake.add("Jet/Pending/jets.json", jets, 5);
            QaService qa = close.value;
            qa.setSourceBucket(fake.client(false));
            try {
                signIn("operator@example.test", "ROLE_ADMIN");
                String load = qa.create("load", "jet", qa.sources("load", "pending").get(0).path("id").asText(), null, null, false).path("id").asText();
                awaitIdle(qa);
                var sent = qa.sendToFinalDataset(load).path("finalDataset");
                assertEquals("gs://example-data/Jet/Final_Dataset/jets.json", sent.path("uri").asText());
                assertEquals("RUN-SENDER1", sent.path("sotRunId").asText());
                assertEquals("PASSED", sent.path("sotStatus").asText());
                assertEquals(3, sent.path("acceptedFindings").path("groups").asInt());
                assertEquals("RUN-SENDER1", sent.path("acceptedFindings").path("runId").asText(), "The decisions saved when the file went to Pending");
                assertTrue(fake.item("Jet/Pending/jets.json").isEmpty(), "Moved: the Pending copy is removed");

                // A Full pipeline run of the Final_Dataset copy passes SOT with the same decisions.
                String again = qa.create("check", "jet", qa.sources("check", "final").get(0).path("id").asText(), null, null, false).path("id").asText();
                awaitIdle(qa);
                var run = qa.getRun(again);
                assertEquals(3, run.path("inheritedIgnoreCount").asInt(), run.path("logs").toString());
                assertTrue(Files.isRegularFile(temporary.resolve("runtime").resolve(again).resolve("review/inherited-ignores.json")));
                assertTrue(run.path("logs").toString().contains("QA accepted on RUN-SENDER1, which this file passed SOT with when it was sent to Final_Dataset"), run.path("logs").toString());
            } finally { org.springframework.security.core.context.SecurityContextHolder.setContext(previous); }
        }
    }

    @Test void movingAPendingFileAlwaysLeavesItInFinalDatasetAndRemovesOnlyTheLoadedBytes() throws Exception {
        var previous = org.springframework.security.core.context.SecurityContextHolder.getContext();
        String cards = "[{\"ID\":\"c1\",\"asset_type\":\"Card\"}]";
        try (var fake = new FakeSourceBucket(); var close = new ServiceCloser(service(PENDING_BRIDGE))) {
            fake.add("Card/Pending/cards.json", cards, 7).add("Card/Pending/swapped.json", cards, 8);
            QaService qa = close.value;
            qa.setSourceBucket(fake.client(true));
            try {
                signIn("operator@example.test", "ROLE_ADMIN");
                java.util.function.Function<String, String> source = name -> {
                    try { return qa.sources("check", "pending").stream().filter(s -> s.path("name").asText().equals(name)).findFirst().orElseThrow().path("id").asText(); }
                    catch (java.io.IOException e) { throw new java.io.UncheckedIOException(e); }
                };
                java.util.function.Supplier<List<String>> finals = () -> fake.items.stream().map(FakeSourceBucket.Item::name).filter(name -> name.startsWith("Card/Final_Dataset/")).sorted().toList();
                // Two Full pipeline runs load the same Pending file.
                String first = qa.create("check", "card", source.apply("cards.json"), null, null, false).path("id").asText();
                awaitIdle(qa);
                String second = qa.create("check", "card", source.apply("cards.json"), null, null, false).path("id").asText();
                awaitIdle(qa);
                var offer = qa.runDetails(first).path("sendOffer");
                assertTrue(offer.path("fromPending").asBoolean(), offer.toString());
                assertFalse(offer.has("finalUri"), "Nothing copied yet");
                assertEquals("gs://example-data/Card/Pending/cards.json", offer.path("pendingUri").asText());

                // Cloud Storage refuses the delete: the copy is made and recorded, and the run still offers the move.
                fake.deleteStatus = 403;
                var refused = assertThrows(ResponseStatusException.class, () -> qa.sendToFinalDataset(first));
                assertEquals(HttpStatus.CONFLICT, refused.getStatusCode());
                assertTrue(refused.getReason().contains("Storage Object User"), refused.getReason());
                assertEquals(List.of("Card/Final_Dataset/cards.json"), finals.get());
                assertTrue(fake.item("Card/Pending/cards.json").isPresent());
                var finish = qa.runDetails(first).path("sendOffer");
                assertTrue(finish.path("fromPending").asBoolean(), finish.toString());
                assertEquals("gs://example-data/Card/Final_Dataset/cards.json", finish.path("finalUri").asText());
                assertFalse(qa.getRun(first).has("pendingCopy"));

                // Finishing it checks the copy in the bucket, finds it unchanged, and only removes the Pending file.
                fake.deleteStatus = 0;
                assertEquals("REMOVED", qa.sendToFinalDataset(first).path("pendingCopy").path("status").asText());
                assertTrue(fake.item("Card/Pending/cards.json").isEmpty());
                assertEquals(List.of("Card/Final_Dataset/cards.json"), finals.get(), "The copy still there is not made twice");
                assertFalse(qa.runDetails(first).has("sendOffer"));
                assertEquals(HttpStatus.CONFLICT, assertThrows(ResponseStatusException.class, () -> qa.sendToFinalDataset(first)).getStatusCode());

                // Someone deletes the Final_Dataset file. The other run's move must still leave the file in Final_Dataset:
                // the portal's record that those bytes were sent there is not proof that they still are.
                fake.items.removeIf(item -> item.name().equals("Card/Final_Dataset/cards.json"));
                var other = qa.sendToFinalDataset(second);
                assertEquals("gs://example-data/Card/Final_Dataset/cards.json", other.path("finalDataset").path("uri").asText());
                assertEquals(cards, new String(fake.item("Card/Final_Dataset/cards.json").orElseThrow().body()));
                assertEquals("ABSENT", other.path("pendingCopy").path("status").asText(), "The Pending file was already gone");

                // A copy made earlier but deleted since is made again before the Pending file is removed.
                String third = qa.create("check", "card", source.apply("swapped.json"), null, null, false).path("id").asText();
                awaitIdle(qa);
                fake.deleteStatus = 403;
                assertThrows(ResponseStatusException.class, () -> qa.sendToFinalDataset(third));
                fake.deleteStatus = 0;
                fake.items.removeIf(item -> item.name().equals("Card/Final_Dataset/swapped.json"));
                var again = qa.sendToFinalDataset(third);
                assertEquals("REMOVED", again.path("pendingCopy").path("status").asText(), again.path("logs").toString());
                assertTrue(fake.item("Card/Final_Dataset/swapped.json").isPresent(), "Added again");
                assertTrue(again.path("logs").toString().contains("is no longer in Final_Dataset with the bytes this run loaded, so the file is added again"), again.path("logs").toString());

                // A Pending file replaced after it was loaded holds other bytes: the loaded file goes to Final_Dataset, the other stays.
                fake.add("Card/Pending/late.json", cards.replace("c1", "c3"), 30);
                String late = qa.create("check", "card", source.apply("late.json"), null, null, false).path("id").asText();
                awaitIdle(qa);
                fake.items.removeIf(item -> item.name().equals("Card/Pending/late.json"));
                fake.add("Card/Pending/late.json", "[{\"ID\":\"c9\",\"asset_type\":\"Card\"}]", 99);
                var kept = qa.sendToFinalDataset(late);
                assertEquals("KEPT", kept.path("pendingCopy").path("status").asText(), kept.path("logs").toString());
                assertEquals(cards.replace("c1", "c3"), new String(fake.item("Card/Final_Dataset/late.json").orElseThrow().body()), "The bytes this run loaded");
                assertTrue(fake.item("Card/Pending/late.json").isPresent(), "Other bytes are never removed");
                assertFalse(kept.has("sendOffer"));
                assertTrue(kept.path("logs").toString().contains("no longer holds the bytes this run loaded"), kept.path("logs").toString());
            } finally { org.springframework.security.core.context.SecurityContextHolder.setContext(previous); }
        }
    }

    private static void signIn(String username, String role) {
        var context = org.springframework.security.core.context.SecurityContextHolder.createEmptyContext();
        context.setAuthentication(org.springframework.security.authentication.UsernamePasswordAuthenticationToken.authenticated(
                username, null, List.of(new org.springframework.security.core.authority.SimpleGrantedAuthority(role))));
        org.springframework.security.core.context.SecurityContextHolder.setContext(context);
    }

    private static class ServiceCloser implements AutoCloseable {
        final QaService value;
        ServiceCloser(QaService value) { this.value = value; }
        public void close() { value.close(); }
    }
}

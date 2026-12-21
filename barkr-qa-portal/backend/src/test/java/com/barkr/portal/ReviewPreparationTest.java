package com.barkr.portal;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.io.IOException;
import java.time.Duration;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

class ReviewPreparationTest {
    private final ObjectMapper json = new ObjectMapper();
    private QaService finishedRun() {
        QaService qa = mock(QaService.class);
        when(qa.getRun("RUN-LARGE")).thenReturn(json.createObjectNode().put("id", "RUN-LARGE").put("mode", "input").put("status", "FAILED"));
        return qa;
    }
    private class SlowReview extends ReviewService {
        final CountDownLatch started = new CountDownLatch(1), release = new CountDownLatch(1);
        final AtomicInteger calls = new AtomicInteger();
        volatile boolean fail;
        SlowReview(QaService qa) { super(qa, ReviewPreparationTest.this.json); }
        @Override public ObjectNode review(String id, String query, int page, String status) throws IOException {
            calls.incrementAndGet(); started.countDown();
            try { if (!release.await(10, TimeUnit.SECONDS)) throw new IOException("Test worker was not released"); }
            catch (InterruptedException e) { Thread.currentThread().interrupt(); throw new IOException(e); }
            if (fail) throw new ResponseStatusException(HttpStatus.REQUEST_TIMEOUT, "Preparing QA review exceeded the preparation time limit.");
            ObjectNode result = json.createObjectNode().put("runId", id).put("page", page).put("query", query).put("filter", status);
            result.putArray("records").addObject().put("id", "row-1");
            return result;
        }
    }
    @Test void slowPreparationReturnsImmediatelyAndPollsShareOneWorker() throws Exception {
        QaService qa = finishedRun(); SlowReview service = new SlowReview(qa);
        try {
            ObjectNode initial = assertTimeoutPreemptively(Duration.ofSeconds(2), () -> service.reviewAsync("RUN-LARGE", "needle", 2, "FAILED"));
            assertTrue(initial.path("preparing").asBoolean());
            assertTrue(service.started.await(3, TimeUnit.SECONDS));
            for (int i = 0; i < 10; i++) assertTrue(service.reviewAsync("RUN-LARGE", "needle", 2, "FAILED").path("preparing").asBoolean());
            assertEquals(1, service.calls.get());
            service.release.countDown();
            ObjectNode result = ready(service);
            assertEquals(2, result.path("page").asInt()); assertEquals("needle", result.path("query").asText());
            assertEquals("FAILED", result.path("filter").asText()); assertEquals("FAILED", qa.getRun("RUN-LARGE").path("status").asText());
            verify(qa, never()).replay(anyString(), any(), anyInt());
        } finally { service.release.countDown(); service.close(); }
    }
    private ObjectNode ready(ReviewService service) throws Exception {
        for (int i = 0; i < 100; i++) {
            ObjectNode result = service.reviewAsync("RUN-LARGE", "needle", 2, "FAILED");
            if (!result.path("preparing").asBoolean()) return result;
            Thread.sleep(10);
        }
        throw new AssertionError("Review never completed");
    }
    @Test void failedPreparationIsReportedAndCanBeRetried() throws Exception {
        SlowReview service = new SlowReview(finishedRun()); service.fail = true;
        try {
            assertTrue(service.reviewAsync("RUN-LARGE", "", 1, "all").path("preparing").asBoolean());
            service.release.countDown();
            var failure = assertThrows(ResponseStatusException.class, () -> ready(service));
            assertEquals(HttpStatus.REQUEST_TIMEOUT, failure.getStatusCode());
            service.fail = false;
            assertEquals("RUN-LARGE", ready(service).path("runId").asText());
        } finally { service.release.countDown(); service.close(); }
    }
    @Test void reviewEndpointReturnsAcceptedAndRetryHintDuringPreparation() throws Exception {
        ReviewService service = mock(ReviewService.class);
        when(service.reviewAsync("RUN-LARGE", "", 1, "all")).thenReturn(json.createObjectNode().put("preparing", true));
        var mvc = MockMvcBuilders.standaloneSetup(new ReviewController(service)).build();
        mvc.perform(get("/api/runs/RUN-LARGE/review")).andExpect(status().isAccepted())
                .andExpect(header().string("Retry-After", "2")).andExpect(jsonPath("$.preparing").value(true));
    }
    @Test void workerTimeoutNamesReviewPreparationAndDoesNotStartARerun(@TempDir Path directory) throws Exception {
        QaService qa = finishedRun();
        Path helper = directory.resolve("slow_review.py");
        Files.writeString(helper, "import time\ntime.sleep(30)\n");
        Path python = Path.of("..", ".venv", "Scripts", "python.exe").toAbsolutePath().normalize();
        if (!Files.isRegularFile(python)) python = Path.of("..", ".venv", "bin", "python").toAbsolutePath().normalize();
        when(qa.pythonCommand()).thenReturn(python.toString()); when(qa.reviewTool()).thenReturn(helper);
        when(qa.projectDirectory()).thenReturn(directory); when(qa.runDirectory("RUN-LARGE")).thenReturn(directory);
        ReviewService service = new ReviewService(qa, json); service.setOperationTimeoutSeconds(1);
        try {
            var failure = assertThrows(ResponseStatusException.class, () -> service.review("RUN-LARGE", "", 1));
            assertEquals(HttpStatus.REQUEST_TIMEOUT, failure.getStatusCode());
            assertTrue(failure.getReason().startsWith("Preparing QA review"));
            assertFalse(failure.getReason().contains("corrected file"));
            verify(qa, never()).replay(anyString(), any(), anyInt());
            assertFalse(Files.exists(directory.resolve("review/index.json")));
        } finally { service.close(); }
    }
}

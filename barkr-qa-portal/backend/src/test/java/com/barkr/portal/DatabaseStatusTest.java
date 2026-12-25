package com.barkr.portal;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.concurrent.Callable;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

import static org.junit.jupiter.api.Assertions.*;

/** The Run page's database status: a stand-in bridge records each check, so no test opens a database connection. */
class DatabaseStatusTest {
    @TempDir Path temporary;
    private final ObjectMapper json = new ObjectMapper();

    /** A stand-in for qa_bridge.py --check-database: logs how it was started, prints noise, then the given result line. */
    private QaService service(String name, String result, double sleepSeconds) throws Exception {
        Path home = temporary.resolve(name), project = home.resolve("engine");
        Files.createDirectories(project);
        Files.writeString(home.resolve("bridge.py"), """
                import json, os, sys, time
                with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'calls.jsonl'), 'a', encoding='utf-8') as calls:
                    calls.write(json.dumps({'argv': sys.argv[1:], 'cwd': os.getcwd(), 'override': os.environ.get('BARKR_ENV_OVERRIDE'),
                                            'encoding': os.environ.get('PYTHONIOENCODING')}) + '\\n')
                time.sleep(%s)
                print('engine noise before the result')
                print(r'''%s''')
                """.formatted(sleepSeconds, result));
        return new QaService(json, project.toString(), home.resolve("runtime").toString(), home.resolve("bridge.py").toString(), "python", 30, 1024);
    }

    private List<JsonNode> calls(String name) throws Exception {
        Path log = temporary.resolve(name).resolve("calls.jsonl");
        List<JsonNode> calls = new ArrayList<>();
        if (Files.exists(log)) for (String line : Files.readAllLines(log)) calls.add(json.readTree(line));
        return calls;
    }

    @Test void aReachableDatabaseIsNamedWithoutConnectionDetailsAndTheResultIsReused() throws Exception {
        QaService qa = service("ok", "{\"reachable\": true, \"database\": \"qa_db\", \"host\": \"10.1.2.3\", \"user\": \"postgres\", \"password\": \"x\"}", 0);
        try {
            ObjectNode status = qa.databaseStatus();
            assertTrue(status.path("reachable").asBoolean());
            assertEquals("qa_db", status.path("database").asText());
            assertEquals(Set.of("reachable", "database", "checkedAt"), Set.copyOf(iterable(status)));
            assertFalse(status.toString().contains("10.1.2.3") || status.toString().contains("postgres"));
            assertEquals(status, qa.databaseStatus(), "a recent result is reused");
            List<JsonNode> calls = calls("ok");
            assertEquals(1, calls.size());
            // The check runs with the run environment: the same bridge, project folder and .env precedence.
            assertEquals(List.of("--project", temporary.resolve("ok/engine").toString(), "--check-database"),
                    json.convertValue(calls.get(0).path("argv"), List.class));
            assertEquals(temporary.resolve("ok/engine").toRealPath().toString(), Path.of(calls.get(0).path("cwd").asText()).toRealPath().toString());
            assertEquals("1", calls.get(0).path("override").asText());
            assertEquals("utf-8", calls.get(0).path("encoding").asText());
        } finally { qa.close(); }
    }

    @Test void knownReasonsAreForwardedAndAnythingElseIsReportedGenerically() throws Exception {
        String refused = "The database or its Cloud SQL proxy is not accepting connections.";
        QaService known = service("refused", "{\"reachable\": false, \"reason\": \"refused\", \"message\": \"" + refused + "\"}", 0);
        QaService unknown = service("raw", "{\"reachable\": false, \"reason\": \"OperationalError\", \"message\": \"connection to server at 10.1.2.3 failed password=hunter2\"}", 0);
        QaService unnamed = service("unnamed", "{\"reachable\": true, \"database\": \"   \"}", 0);
        QaService crashed = service("crashed", "Traceback: OperationalError at 10.1.2.3", 0);
        try {
            ObjectNode status = known.databaseStatus();
            assertFalse(status.path("reachable").asBoolean());
            assertEquals("refused", status.path("reason").asText());
            assertEquals(refused, status.path("message").asText());
            assertFalse(status.has("database"));
            for (QaService qa : List.of(unknown, unnamed, crashed)) {
                ObjectNode generic = qa.databaseStatus();
                assertFalse(generic.path("reachable").asBoolean());
                assertEquals("unavailable", generic.path("reason").asText());
                assertEquals("The database status check could not run on the server.", generic.path("message").asText());
                assertFalse(generic.toString().contains("10.1.2.3") || generic.toString().contains("hunter2") || generic.toString().contains("Traceback"));
            }
        } finally { for (QaService qa : List.of(known, unknown, unnamed, crashed)) qa.close(); }
    }

    @Test void concurrentRequestsShareOneCheck() throws Exception {
        QaService qa = service("shared", "{\"reachable\": true, \"database\": \"qa_db\"}", 1.5);
        var pool = Executors.newFixedThreadPool(4);
        try {
            List<Callable<ObjectNode>> requests = new ArrayList<>();
            for (int i = 0; i < 4; i++) requests.add(qa::databaseStatus);
            for (Future<ObjectNode> result : pool.invokeAll(requests)) assertEquals("qa_db", result.get().path("database").asText());
            assertEquals(1, calls("shared").size());
        } finally { pool.shutdownNow(); qa.close(); }
    }

    @Test void aFailureIsCheckedAgainSoonerThanASuccess() throws Exception {
        QaService down = service("down", "{\"reachable\": false, \"reason\": \"timeout\", \"message\": \"The database did not answer in time.\"}", 0);
        QaService up = service("up", "{\"reachable\": true, \"database\": \"qa_db\"}", 0);
        try {
            for (QaService qa : List.of(down, up)) qa.setDatabaseStatusTimings(Duration.ofMinutes(1), Duration.ZERO, Duration.ofSeconds(20));
            down.databaseStatus(); down.databaseStatus();
            up.databaseStatus(); up.databaseStatus();
            assertEquals(2, calls("down").size(), "a failed check is not reused, so Check again sees a recovered database");
            assertEquals(1, calls("up").size());
        } finally { down.close(); up.close(); }
    }

    @Test void aCheckThatDoesNotFinishIsStoppedAndReportedAsATimeout() throws Exception {
        QaService qa = service("slow", "{\"reachable\": true, \"database\": \"qa_db\"}", 30);
        try {
            qa.setDatabaseStatusTimings(Duration.ofSeconds(15), Duration.ofSeconds(5), Duration.ofSeconds(1));
            long started = System.nanoTime();
            ObjectNode status = qa.databaseStatus();
            assertTrue(Duration.ofNanos(System.nanoTime() - started).toSeconds() < 15);
            assertFalse(status.path("reachable").asBoolean());
            assertEquals("timeout", status.path("reason").asText());
        } finally { qa.close(); }
    }

    private static List<String> iterable(ObjectNode node) {
        List<String> names = new ArrayList<>();
        node.fieldNames().forEachRemaining(names::add);
        return names;
    }
}

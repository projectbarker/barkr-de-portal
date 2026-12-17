package com.barkr.portal;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

import java.io.IOException;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionException;
import java.util.concurrent.TimeUnit;

@Service
public class DatabaseConfigurationService {
    private final QaService qa;
    private final ObjectMapper json;

    public DatabaseConfigurationService(QaService qa, ObjectMapper json) { this.qa = qa; this.json = json; }

    public ObjectNode read() throws IOException { return invoke("read", json.createObjectNode()); }

    public ObjectNode catalog(String project, String instance) throws IOException {
        requireEditable();
        return invoke("catalog", json.createObjectNode().put("project", project).put("instance", instance));
    }

    public ObjectNode test(JsonNode request) throws IOException { return invoke("test", request); }

    public ObjectNode save(JsonNode request) throws IOException {
        requireEditable();
        synchronized (qa) {
            if (!qa.health().path("activeRun").isNull()) throw new ResponseStatusException(HttpStatus.CONFLICT, "Wait for the active pipeline to finish before changing database settings.");
            return invoke("save", request);
        }
    }

    /** Hosted portals take the connection from the deployment; database_settings.py refuses too, as a second check. */
    private void requireEditable() {
        if (qa.managedConfig()) throw new ResponseStatusException(HttpStatus.CONFLICT, MANAGED);
    }

    static final String MANAGED = "Database settings are managed by the deployment. Change them in the production environment and redeploy.";

    private ObjectNode invoke(String operation, JsonNode request) throws IOException {
        if (request == null || !request.isObject() || json.writeValueAsBytes(request).length > 16384)
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Provide valid database settings.");
        ProcessBuilder builder = new ProcessBuilder(List.of(qa.pythonCommand(), qa.reviewTool().resolveSibling("database_settings.py").toString(),
                operation, "--workspace", qa.projectDirectory().getParent().toString())).redirectError(ProcessBuilder.Redirect.DISCARD);
        builder.environment().put("PYTHONIOENCODING", "utf-8");
        Process process = builder.start();
        try {
            CompletableFuture<byte[]> output = CompletableFuture.supplyAsync(() -> {
                try { return process.getInputStream().readNBytes(1_048_577); }
                catch (IOException ex) { throw new CompletionException(ex); }
            });
            try (var input = process.getOutputStream()) { json.writeValue(input, request); }
            if (!process.waitFor(70, TimeUnit.SECONDS)) throw new ResponseStatusException(HttpStatus.GATEWAY_TIMEOUT, "Database settings took too long to respond. Try again.");
            if (process.exitValue() != 0) throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Database settings are unavailable. Check the portal's Python setup.");
            byte[] bytes = output.join();
            if (bytes.length > 1_048_576) throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Database settings response was too large.");
            JsonNode response = json.readTree(bytes);
            if (response == null || !response.path("ok").asBoolean()) {
                String code = response == null ? "unavailable" : response.path("code").asText();
                HttpStatus status = switch (code) {
                    case "conflict", "managed" -> HttpStatus.CONFLICT;
                    case "invalid", "connection_failed" -> HttpStatus.BAD_REQUEST;
                    default -> HttpStatus.SERVICE_UNAVAILABLE;
                };
                throw new ResponseStatusException(status, response == null ? "Database settings are unavailable." : response.path("message").asText("Database settings are unavailable."));
            }
            return (ObjectNode) response.path("data");
        } catch (InterruptedException ex) {
            Thread.currentThread().interrupt();
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Database settings request interrupted.");
        } catch (CompletionException ex) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Database settings are unavailable.");
        } finally { if (process.isAlive()) process.destroyForcibly(); }
    }
}

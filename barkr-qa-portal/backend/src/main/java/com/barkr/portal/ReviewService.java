package com.barkr.portal;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionException;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.stream.Stream;

@Service
public class ReviewService {
    private final QaService qa;
    private final ObjectMapper json;
    private final Map<String, Object> locks = new ConcurrentHashMap<>();
    private final Map<String, CompletableFuture<Void>> preparations = new ConcurrentHashMap<>();
    // A large review must not compete with other review builders for VM memory.
    private final ThreadPoolExecutor preparationExecutor = new ThreadPoolExecutor(1, 1, 0, TimeUnit.SECONDS,
            new ArrayBlockingQueue<>(4), work -> { Thread thread = new Thread(work, "qa-review-preparation"); thread.setDaemon(true); return thread; });
    private long operationTimeoutSeconds = 900;
    public ReviewService(QaService qa, ObjectMapper json) { this.qa = qa; this.json = json; }
    @org.springframework.beans.factory.annotation.Value("${portal.review-timeout-seconds:900}")
    void setOperationTimeoutSeconds(long seconds) {
        if (seconds < 1) throw new IllegalArgumentException("Review timeout must be positive.");
        operationTimeoutSeconds = seconds;
    }
    @jakarta.annotation.PreDestroy
    void close() { preparationExecutor.shutdownNow(); }

    public ObjectNode reviewAsync(String id, String query, int page, String status) throws IOException {
        requireFinished(id);
        CompletableFuture<Void> preparation;
        try {
            preparation = preparations.computeIfAbsent(id, key -> {
                CompletableFuture<Void> future = new CompletableFuture<>();
                preparationExecutor.execute(() -> {
                    try { review(key, "", 1, "all"); future.complete(null); }
                    catch (Throwable failure) {
                        future.completeExceptionally(failure);
                        if (failure instanceof Error error) throw error;
                    }
                });
                return future;
            });
        } catch (RejectedExecutionException busy) {
            throw error(HttpStatus.TOO_MANY_REQUESTS, "Other QA reviews are being prepared. Please retry shortly.");
        }
        if (!preparation.isDone()) return json.createObjectNode().put("preparing", true).put("runId", id)
                .put("message", "Preparing QA review. Large files can take several minutes; this page will update automatically.");
        try { preparation.join(); }
        catch (CompletionException failed) {
            preparations.remove(id, preparation); // A deliberate retry can start a fresh preparation.
            Throwable cause = failed.getCause();
            if (cause instanceof IOException io) throw io;
            if (cause instanceof RuntimeException runtime) throw runtime;
            throw new IOException("Unable to prepare QA review.", cause);
        }
        return review(id, query, page, status);
    }
    @org.springframework.context.event.EventListener(org.springframework.boot.context.event.ApplicationReadyEvent.class)
    void warmRecentIndexes() {
        record Candidate(String id, long touched) {}
        List<Candidate> candidates = new ArrayList<>();
        for (ObjectNode run : qa.listRuns()) {
            if (run.path("mode").asText().equals("load") || !Set.of("PASSED", "FAILED", "WARNING").contains(run.path("status").asText())) continue;
            try {
                Path directory = qa.runDirectory(run.path("id").asText()).resolve("review");
                if (!Files.isDirectory(directory)) continue;
                try (Stream<Path> files = Files.list(directory)) {
                    long touched = 0;
                    for (Path file : files.filter(path -> path.getFileName().toString().startsWith("page-index-v3-") && Files.isRegularFile(path)).toList()) touched = Math.max(touched, Files.getLastModifiedTime(file).toMillis());
                    if (touched > 0) candidates.add(new Candidate(run.path("id").asText(), touched));
                }
            } catch (IOException | RuntimeException ignored) { /* Normal requests report any unavailable run. */ }
        }
        List<String> recent = candidates.stream().sorted(Comparator.comparingLong(Candidate::touched).reversed()).limit(2).map(Candidate::id).toList();
        for (String id : recent) try { reviewAsync(id, "", 1, "all"); } catch (IOException | RuntimeException ignored) { /* Warm-up never prevents portal startup. */ }
    }
    private Object lock(String id) { return locks.computeIfAbsent(id, key -> new Object()); }
    private static ResponseStatusException error(HttpStatus status, String message) { return new ResponseStatusException(status, message); }

    private ObjectNode requireFinished(String id) {
        ObjectNode run = qa.getRun(id);
        if (!QaService.TERMINAL.contains(run.path("status").asText())) throw error(HttpStatus.CONFLICT, "QA is still running.");
        return run;
    }

    private Path source(String id) throws IOException {
        Path directory = qa.runDirectory(id).resolve("input");
        if (!Files.isDirectory(directory)) return null;
        try (Stream<Path> files = Files.list(directory)) {
            Path path = files.filter(p -> Files.isRegularFile(p) && !Files.isSymbolicLink(p) && p.toString().toLowerCase(Locale.ROOT).endsWith(".json")).findFirst().orElse(null);
            if (path != null && !path.toRealPath().startsWith(directory.toRealPath())) throw error(HttpStatus.BAD_REQUEST, "Invalid source path.");
            return path;
        }
    }

    private Path indexFile(String id) throws IOException {
        ObjectNode run = requireFinished(id);
        Path directory = qa.runDirectory(id).resolve("review");
        Files.createDirectories(directory);
        Path index = directory.resolve("index.json");
        boolean rebuild = !Files.isRegularFile(index);
        if (!rebuild) {
            try { rebuild = new ReviewIndexReader(json).metadata(index).path("formatVersion").asInt() < 2; }
            catch (IOException e) { rebuild = true; }
        }
        if (rebuild) {
            Path input = source(id);
            List<String> args = new ArrayList<>(List.of("prepare", "--evidence", qa.runDirectory(id).resolve("artifacts/evidence.json").toString(), "--mode", run.path("mode").asText(), "--output", index.toString()));
            if (input != null) args.addAll(List.of("--source", input.toString()));
            args.addAll(List.of("--asset", run.path("asset").asText("all")));
            if (run.has("limit")) args.addAll(List.of("--limit", run.path("limit").asText()));
            tool(directory, args);
        }
        ObjectNode result = new ReviewIndexReader(json).metadata(index);
        if (run.hasNonNull("fileSha256") && !run.path("fileSha256").asText().equals(result.path("sourceHash").asText())) throw error(HttpStatus.CONFLICT, "The retained source no longer matches the file checked by this run.");
        Path origins = directory.resolve("legacy-origins-v1.json");
        if (result.path("formatVersion").asInt() == 2 && Files.isRegularFile(qa.runDirectory(id).resolve("artifacts/sot_report_original_issues.json")) && !Files.isRegularFile(origins)) {
            List<String> args = new ArrayList<>(List.of("origins", "--evidence", qa.runDirectory(id).resolve("artifacts/evidence.json").toString(), "--mode", run.path("mode").asText(), "--output", origins.toString()));
            Path input = source(id); if (input != null) args.addAll(List.of("--source", input.toString()));
            tool(directory, args);
        }
        return index;
    }

    private ReviewIndexReader reader(Path index) throws IOException {
        Path origins = index.resolveSibling("legacy-origins-v1.json");
        return Files.isRegularFile(origins) ? new ReviewIndexReader(json, origins) : new ReviewIndexReader(json);
    }

    private ObjectNode draft(String id) throws IOException {
        Path path = qa.runDirectory(id).resolve("review/draft.json");
        if (Files.isRegularFile(path)) return (ObjectNode) json.readTree(path.toFile());
        ObjectNode state = json.createObjectNode().put("version", 0);
        state.putArray("changes"); state.putArray("history");
        return state;
    }

    public ObjectNode review(String id, String query, int page) throws IOException {
        return review(id, query, page, "all");
    }

    private ObjectNode publicField(JsonNode finding, Map<String, JsonNode> values) {
        ObjectNode copy = finding.deepCopy();
        copy.remove(List.of("pointer", "originalMissing"));
        boolean corrected = values.containsKey(copy.path("id").asText());
        copy.put("corrected", corrected);
        copy.set("correctionValue", corrected ? values.get(copy.path("id").asText()) : copy.path("originalValue"));
        if (copy.path("correctionValue").isNumber()) copy.put("correctionNumberText", copy.path("correctionValue").toString());
        return copy;
    }

    public ObjectNode review(String id, String query, int page, String status) throws IOException {
        synchronized (lock(id)) {
            IssueIgnoreStore.Snapshot decisions = qa.ignoredIssues(id);
            Path file = indexFile(id);
            String projectionKey = decisions.ignored().isEmpty() ? "all" : "ignored:" + String.join(":", new TreeSet<>(decisions.ignored()));
            ObjectNode index = reader(file).page(file, query, page, status, decisions.ignored().isEmpty() ? null : record -> IgnoredReview.project(record, decisions.ignored()), projectionKey);
            ObjectNode draft = draft(id);
            Map<String, JsonNode> values = new HashMap<>();
            for (JsonNode change : draft.path("changes")) values.put(change.path("id").asText(), change.get("value"));
            ObjectNode result = json.createObjectNode().put("runId", id).put("version", draft.path("version").asInt());
            for (String key : List.of("total", "editableCount", "findingCount", "page", "pages", "passedRecords", "failedRecords", "uncheckedRecords", "ignoredRecords", "ignoredFindingCount")) result.set(key, index.path(key));
            result.put("ignoreVersion", decisions.version());
            result.set("history", draft.path("history"));
            ArrayNode records = result.putArray("records");
            ArrayNode rows = result.putArray("rows");
            Set<String> failedIds = new HashSet<>();
            for (JsonNode finding : index.path("rows")) failedIds.add(finding.path("id").asText());
            for (JsonNode record : index.path("records")) {
                ObjectNode copy = record.deepCopy();
                ArrayNode fields = copy.putArray("fields");
                for (JsonNode field : record.path("fields")) {
                    ObjectNode exposed = publicField(field, values);
                    fields.add(exposed);
                    if (failedIds.contains(field.path("id").asText()) && !field.path("status").asText().equals("IGNORED")) rows.add(exposed.deepCopy());
                }
                records.add(copy);
            }
            result.put("hasSource", source(id) != null);
            return result;
        }
    }

    public ObjectNode save(String id, JsonNode request) throws IOException {
        synchronized (lock(id)) {
            ActivityLog.run(requireFinished(id));
            JsonNode requestedEdits = request.path("changes");
            if (!requestedEdits.isArray() || requestedEdits.isEmpty() || requestedEdits.size() > 5000) throw error(HttpStatus.BAD_REQUEST, "Provide between 1 and 5,000 field corrections.");
            Set<String> requestedIds = new HashSet<>();
            for (JsonNode edit : requestedEdits) requestedIds.add(edit.path("id").asText());
            Path file = indexFile(id);
            ObjectNode index = reader(file).selectedRows(file, requestedIds);
            ObjectNode previous = draft(id);
            if (!request.path("version").isIntegralNumber() || !request.path("version").canConvertToInt() || request.path("version").asInt() != previous.path("version").asInt()) throw error(HttpStatus.CONFLICT, "Corrections changed in another session. Reload the review before saving.");
            JsonNode edits = request.path("changes");
            if (!edits.isArray() || edits.isEmpty() || edits.size() > 5000) throw error(HttpStatus.BAD_REQUEST, "Provide between 1 and 5,000 field corrections.");
            Path input = source(id);
            if (input == null) throw error(HttpStatus.BAD_REQUEST, "This run has no JSON source file to correct.");
            Map<String, JsonNode> allowed = new HashMap<>();
            for (JsonNode row : index.path("rows")) if (row.path("editable").asBoolean()) allowed.put(row.path("id").asText(), row);
            LinkedHashMap<String, JsonNode> changes = new LinkedHashMap<>();
            for (JsonNode change : previous.path("changes")) changes.put(change.path("id").asText(), change);
            ArrayNode audit = json.createArrayNode();
            Set<String> seen = new HashSet<>();
            for (JsonNode edit : edits) {
                String key = edit.path("id").asText();
                if (!allowed.containsKey(key) || !edit.has("value") || !seen.add(key)) throw error(HttpStatus.BAD_REQUEST, "Only failed fields with unique source locations can be edited.");
                if (json.writeValueAsBytes(edit.get("value")).length > 1024 * 1024) throw error(HttpStatus.BAD_REQUEST, "A correction exceeds the 1 MB field limit.");
                ObjectNode change = json.createObjectNode().put("id", key);
                JsonNode correctedValue = edit.get("value");
                if (edit.has("numberText")) {
                    String number = edit.path("numberText").asText("");
                    if (!correctedValue.isNumber() || !edit.path("numberText").isTextual() || number.length() > 256 || !number.matches("-?(?:0|[1-9][0-9]*)(?:\\.[0-9]+)?(?:[eE][+-]?[0-9]+)?"))
                        throw error(HttpStatus.BAD_REQUEST, "Provide a valid JSON number for this correction.");
                    correctedValue = json.readTree(number);
                    if (correctedValue.isFloatingPointNumber() && !Double.isFinite(correctedValue.doubleValue())) throw error(HttpStatus.BAD_REQUEST, "Provide a finite number.");
                }
                change.set("value", correctedValue);
                JsonNode before = changes.containsKey(key) ? changes.get(key).get("value") : allowed.get(key).get("originalValue");
                changes.put(key, change);
                ObjectNode entry = audit.addObject().put("id", key).put("recordId", allowed.get(key).path("recordId").asText()).put("field", allowed.get(key).path("field").asText());
                entry.set("before", before); entry.set("after", correctedValue);
            }
            int version = previous.path("version").asInt() + 1;
            ObjectNode state = previous.deepCopy();
            state.put("version", version).put("savedAt", Instant.now().toString());
            state.set("changes", json.valueToTree(changes.values()));
            state.withArray("history").addObject().put("version", version).put("at", state.path("savedAt").asText()).set("changes", audit);
            Path directory = qa.runDirectory(id).resolve("review");
            Path revision = directory.resolve("revision-" + version);
            Files.createDirectories(revision);
            Path specification = revision.resolve("corrections.json");
            json.writerWithDefaultPrettyPrinter().writeValue(specification.toFile(), state);
            Path corrected = revision.resolve(input.getFileName());
            tool(directory, List.of("apply", "--source", input.toString(), "--review", directory.resolve("index.json").toString(), "--corrections", specification.toString(), "--output", corrected.toString()));
            state.put("correctedFile", "revision-" + version + "/" + input.getFileName());
            atomicWrite(directory.resolve("draft.json"), state);
            ActivityLog.detail("revision", version);
            ActivityLog.detail("savedFields", edits.size());
            return json.createObjectNode().put("version", version).put("savedFields", edits.size()).put("savedAt", state.path("savedAt").asText());
        }
    }

    public ObjectNode rerun(String id, int version) throws IOException {
        synchronized (lock(id)) {
            requireFinished(id);
            ObjectNode draft = draft(id);
            if (version != draft.path("version").asInt()) throw error(HttpStatus.CONFLICT, "The saved corrections changed. Reload before rerunning QA.");
            return qa.replay(id, version > 0 ? correctedFile(id) : null, version);
        }
    }

    public Path correctedFile(String id) throws IOException {
        synchronized (lock(id)) {
            requireFinished(id);
            ObjectNode draft = draft(id);
            Path directory = qa.runDirectory(id).resolve("review").toAbsolutePath().normalize();
            Path file = directory.resolve(draft.path("correctedFile").asText("missing")).normalize();
            if (!file.startsWith(directory) || !Files.isRegularFile(file) || !file.toRealPath().startsWith(directory.toRealPath())) throw error(HttpStatus.NOT_FOUND, "Save corrections before downloading the corrected file.");
            return file;
        }
    }

    private void atomicWrite(Path target, JsonNode data) throws IOException {
        Path temporary = target.resolveSibling(target.getFileName() + ".tmp");
        json.writerWithDefaultPrettyPrinter().writeValue(temporary.toFile(), data);
        try { Files.move(temporary, target, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE); }
        catch (AtomicMoveNotSupportedException e) { Files.move(temporary, target, StandardCopyOption.REPLACE_EXISTING); }
    }

    private void tool(Path directory, List<String> arguments) throws IOException {
        List<String> command = new ArrayList<>(List.of(qa.pythonCommand(), qa.reviewTool().toString(), arguments.get(0), "--project", qa.projectDirectory().toString()));
        command.addAll(arguments.subList(1, arguments.size()));
        Path log = directory.resolve("operation.log");
        ProcessBuilder builder = new ProcessBuilder(command).redirectErrorStream(true).redirectOutput(log.toFile());
        builder.environment().put("PYTHONIOENCODING", "utf-8");
        Process process = builder.start();
        try {
            if (!process.waitFor(operationTimeoutSeconds, TimeUnit.SECONDS)) {
                // Wait for the stopped tool to exit, so it no longer holds operation.log or writes to the run's review folder.
                process.descendants().forEach(ProcessHandle::destroyForcibly);
                process.destroyForcibly().waitFor(10, TimeUnit.SECONDS);
                String operation = arguments.get(0).equals("apply") ? "Writing the corrected JSON" : "Preparing QA review";
                throw error(HttpStatus.REQUEST_TIMEOUT, operation + " exceeded the preparation time limit. Retry, or ask an administrator to check the review worker logs.");
            }
            if (process.exitValue() != 0) {
                String message = Files.readString(log, StandardCharsets.UTF_8);
                throw error(HttpStatus.BAD_REQUEST, message.substring(0, Math.min(message.length(), 2000)).trim());
            }
        } catch (InterruptedException e) { process.destroyForcibly(); Thread.currentThread().interrupt(); throw new IOException("Review operation interrupted", e); }
    }
}

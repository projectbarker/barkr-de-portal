package com.barkr.portal;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;

/** Run-scoped review decisions; original validation evidence is never rewritten. */
final class IssueIgnoreStore {
    record Snapshot(Set<String> ignored, int version) {}
    private final ObjectMapper json;
    private final Path runtime;
    private final Map<String, Object> locks = new ConcurrentHashMap<>();
    IssueIgnoreStore(ObjectMapper json, Path runtime) { this.json = json; this.runtime = runtime; }
    static String key(String field, String issue) { return MappingService.hash((field.length() + ":" + field + issue).getBytes(StandardCharsets.UTF_8)); }
    private Path path(String run) { return runtime.resolve(run).resolve("review/ignored-issues.json"); }
    private ObjectNode state(String run) throws IOException {
        Path path = path(run);
        if (Files.isSymbolicLink(path)) throw new IOException("Invalid ignore state path.");
        if (Files.isRegularFile(path)) return (ObjectNode) json.readTree(path.toFile());
        ObjectNode result = json.createObjectNode().put("version", 0); result.putArray("entries"); result.putArray("history"); return result;
    }
    Snapshot read(String run, String sourceVersion) throws IOException {
        ObjectNode state = state(run); Set<String> ignored = new HashSet<>();
        for (JsonNode entry : state.path("entries")) if (entry.path("sourceVersion").asText().equals(sourceVersion) && entry.path("ignored").asBoolean()) ignored.add(entry.path("id").asText());
        return new Snapshot(Set.copyOf(ignored), state.path("version").asInt());
    }
    void set(String run, String sourceVersion, String field, String issue, boolean ignored) throws IOException {
        setColumn(run, sourceVersion, field, List.of(issue), ignored);
    }
    void setColumn(String run, String sourceVersion, String field, Collection<String> issues, boolean ignored) throws IOException {
        synchronized (locks.computeIfAbsent(run, unused -> new Object())) {
            ObjectNode state = state(run);
            String at = Instant.now().toString(); boolean changed = false;
            for (String issue : new LinkedHashSet<>(issues)) {
                ObjectNode target = null; String key = key(field, issue);
                for (JsonNode entry : state.path("entries")) if (entry.path("id").asText().equals(key) && entry.path("sourceVersion").asText().equals(sourceVersion)) { target = (ObjectNode) entry; break; }
                if (target != null && target.path("ignored").asBoolean() == ignored) continue;
                if (target == null && !ignored) continue;
                if (target == null) target = state.withArray("entries").addObject().put("id", key).put("sourceVersion", sourceVersion).put("problematicKey", field).put("issue", issue);
                target.put("ignored", ignored).put("updatedAt", at); changed = true;
                state.withArray("history").addObject().put("id", key).put("sourceVersion", sourceVersion).put("action", ignored ? "IGNORE" : "RESTORE").put("problematicKey", field).put("issue", issue).put("at", at);
            }
            if (!changed) return;
            state.put("version", state.path("version").asInt() + 1).put("updatedAt", at);
            Path path = path(run); Files.createDirectories(path.getParent()); Path temporary = Files.createTempFile(path.getParent(), ".ignore-", ".tmp");
            try {
                json.writerWithDefaultPrettyPrinter().writeValue(temporary.toFile(), state);
                for (int attempt = 0; ; attempt++) {
                    try { Files.move(temporary, path, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE); break; }
                    catch (FileSystemException ex) {
                        if (attempt >= 4 || ex instanceof AtomicMoveNotSupportedException) throw ex;
                        try { Thread.sleep(15L << attempt); }
                        catch (InterruptedException interrupted) { Thread.currentThread().interrupt(); throw new IOException("Saving the ignore decision was interrupted.", interrupted); }
                    }
                }
            }
            finally { Files.deleteIfExists(temporary); }
        }
    }
}

package com.barkr.portal;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import java.io.IOException;
import java.nio.file.*;
import java.time.*;
import java.util.*;
import java.util.stream.Stream;

/** Immutable, atomically published activity files; no appends or full-history arrays. */
@Service
public class ActivityLog {
    static final Map<String, String> ACTIONS;
    static {
        Map<String, String> actions = new LinkedHashMap<>();
        actions.put("RUN_STARTED", "Pipeline started"); actions.put("RUN_RERUN", "Pipeline rerun");
        actions.put("RUN_RESUMED", "Pipeline resumed"); actions.put("RUN_CANCELLED", "Pipeline cancelled");
        actions.put("RUN_SENT_TO_PENDING", "Sent to Pending"); actions.put("RUN_SENT_TO_FINAL_DATASET", "Sent to Final_Dataset");
        actions.put("RUN_MOVED_TO_FINAL_DATASET", "Moved to Final_Dataset");
        actions.put("FINDINGS_IGNORED", "Findings ignored"); actions.put("FINDINGS_RESTORED", "Findings restored");
        actions.put("FINDINGS_UPDATED", "Findings update attempted"); actions.put("CORRECTIONS_SAVED", "Corrections saved");
        actions.put("USER_CREATED", "User created"); actions.put("USER_UPDATED", "User access updated");
        ACTIONS = Collections.unmodifiableMap(actions);
    }
    private static final Set<String> DETAIL_KEYS = Set.of("mode", "asset", "limit", "balanced", "parentRunId", "correctionRevision",
            "stage", "column", "reportId", "savedFields", "revision", "targetUser", "previousRole", "role", "previousEnabled", "enabled", "requestId", "pendingCopy");
    private static final ThreadLocal<ObjectNode> CURRENT = new ThreadLocal<>();
    private static final org.slf4j.Logger LOG = org.slf4j.LoggerFactory.getLogger(ActivityLog.class);
    private final ObjectMapper json;
    private final Path root;
    private volatile String lastWriteFailure = "";

    public ActivityLog(ObjectMapper json, @Value("${portal.runtime-dir}") String runtime) {
        this.json = json; root = Path.of(runtime).toAbsolutePath().normalize().resolve("activity");
    }

    void begin(String action, String runId, String target) {
        ObjectNode event = json.createObjectNode().put("id", UUID.randomUUID().toString()).put("action", action)
                .put("user", RunVisibility.signedIn() ? RunVisibility.authentication().getName() : "")
                .put("role", RunVisibility.signedIn() ? RunVisibility.authentication().getAuthorities().stream()
                        .map(a -> a.getAuthority()).filter(a -> a.equals("ROLE_ADMIN") || a.equals("ROLE_QA"))
                        .map(a -> a.substring(5)).sorted().findFirst().orElse("") : "")
                .put("runId", bounded(runId)).put("target", bounded(target)).put("filename", "");
        event.putObject("details"); CURRENT.set(event);
    }
    static void detail(String key, Object value) {
        ObjectNode event = CURRENT.get();
        if (event == null || !DETAIL_KEYS.contains(key) || value == null) return;
        ObjectNode details = (ObjectNode) event.get("details");
        if (value instanceof Boolean flag) details.put(key, flag);
        else if (value instanceof Integer number) details.put(key, number);
        else details.put(key, bounded(String.valueOf(value)));
    }
    static void action(String action) { if (CURRENT.get() != null && ACTIONS.containsKey(action)) CURRENT.get().put("action", action); }
    static void run(JsonNode run) {
        ObjectNode event = CURRENT.get(); if (event == null) return;
        event.put("runId", bounded(run.path("id").asText())).put("filename", bounded(run.path("filename").asText()));
        for (String key : List.of("mode", "asset", "parentRunId", "correctionRevision")) if (run.hasNonNull(key)) detail(key, run.path(key).asText());
        if (run.hasNonNull("limit")) detail("limit", run.path("limit").asInt());
        if (run.hasNonNull("balanced")) detail("balanced", run.path("balanced").asBoolean());
    }
    void finish(int status) {
        ObjectNode event = CURRENT.get(); CURRENT.remove(); if (event == null) return;
        Instant now = Instant.now();
        event.put("at", now.toString()).put("status", status)
                .put("outcome", status == 401 || status == 403 ? "DENIED" : status >= 400 ? "FAILED" : "SUCCEEDED");
        Path directory = root.resolve(now.atZone(ZoneOffset.UTC).toLocalDate().toString());
        Path temporary = null;
        try {
            Files.createDirectories(directory);
            temporary = Files.createTempFile(directory, ".activity-", ".tmp");
            json.writeValue(temporary.toFile(), event);
            Path target = directory.resolve(String.format(Locale.ROOT, "%019d-%s.json", now.toEpochMilli(), event.path("id").asText()));
            try { Files.move(temporary, target, StandardCopyOption.ATOMIC_MOVE); }
            catch (AtomicMoveNotSupportedException e) { Files.move(temporary, target); }
        } catch (IOException | RuntimeException failure) {
            lastWriteFailure = now.toString();
            // Logging failure cannot turn a completed database mutation into a misleading failed request.
            LOG.error("Could not persist activity event {} ({})", event.path("id").asText(), failure.getClass().getSimpleName());
        } finally { if (temporary != null) try { Files.deleteIfExists(temporary); } catch (IOException ignored) {} }
    }
    private static String bounded(String value) { return value == null ? "" : value.substring(0, Math.min(240, value.length())); }

    @org.springframework.security.access.prepost.PreAuthorize("hasRole('ADMIN')")
    public ObjectNode query(String user, String action, String runId, String from, String to, int page, int pageSize) throws IOException {
        if (page < 1 || pageSize < 1 || pageSize > 100 || (!action.isBlank() && !ACTIONS.containsKey(action))) throw bad("Choose a valid action and page size between 1 and 100.");
        Instant start = instant(from), end = instant(to);
        if (start != null && end != null && !start.isBefore(end)) throw bad("The end date must be after the start date.");
        String userFilter = user.trim().toLowerCase(Locale.ROOT), runFilter = runId.trim().toLowerCase(Locale.ROOT);
        long offset = (long) (page - 1) * pageSize, total = 0, unreadable = 0;
        var rows = json.createArrayNode();
        if (Files.isDirectory(root, LinkOption.NOFOLLOW_LINKS) && !Files.isSymbolicLink(root)) {
            try (Stream<Path> days = Files.list(root)) {
                for (Path day : days.filter(p -> p.getFileName().toString().matches("\\d{4}-\\d{2}-\\d{2}") && Files.isDirectory(p, LinkOption.NOFOLLOW_LINKS) && !Files.isSymbolicLink(p))
                        .sorted(Comparator.reverseOrder()).toList()) {
                    String date = day.getFileName().toString();
                    if (start != null && date.compareTo(start.atZone(ZoneOffset.UTC).toLocalDate().toString()) < 0) continue;
                    if (end != null && date.compareTo(end.atZone(ZoneOffset.UTC).toLocalDate().toString()) > 0) continue;
                    try (Stream<Path> files = Files.list(day)) {
                        for (Iterator<Path> it = files.filter(p -> p.getFileName().toString().matches("[0-9]{19}-[0-9a-f-]{36}\\.json") && Files.isRegularFile(p, LinkOption.NOFOLLOW_LINKS) && !Files.isSymbolicLink(p))
                                .sorted(Comparator.reverseOrder()).iterator(); it.hasNext();) {
                            JsonNode event;
                            try {
                                Path file = it.next(); if (Files.size(file) > 16384) { unreadable++; continue; }
                                event = json.readTree(file.toFile());
                                if (!event.isObject() || !ACTIONS.containsKey(event.path("action").asText())
                                        || !event.path("id").isTextual() || !event.path("user").isTextual() || !event.path("role").isTextual()
                                        || !event.path("details").isObject() || !Set.of("SUCCEEDED", "FAILED", "DENIED").contains(event.path("outcome").asText())) { unreadable++; continue; }
                                Instant at = Instant.parse(event.path("at").asText());
                                if ((start != null && at.isBefore(start)) || (end != null && !at.isBefore(end))) continue;
                            } catch (IOException | RuntimeException invalid) { unreadable++; continue; }
                            if (!event.path("user").asText().toLowerCase(Locale.ROOT).contains(userFilter)
                                    || !event.path("runId").asText().toLowerCase(Locale.ROOT).contains(runFilter)
                                    || (!action.isBlank() && !action.equals(event.path("action").asText()))) continue;
                            if (total >= offset && rows.size() < pageSize) rows.add(event);
                            total++;
                        }
                    }
                }
            }
        }
        ObjectNode result = json.createObjectNode().put("total", total).put("page", page).put("pageSize", pageSize)
                .put("pages", Math.max(1, (total + pageSize - 1) / pageSize)).put("unreadable", unreadable);
        result.set("rows", rows);
        var options = result.putArray("actions"); ACTIONS.forEach((value, label) -> options.addObject().put("value", value).put("label", label));
        if (!lastWriteFailure.isBlank()) result.put("warning", "Some actions could not be recorded. Check the server logs.").put("lastWriteFailure", lastWriteFailure);
        if (unreadable > 0) result.put("warning", "Some saved activity entries could not be read. Check the server logs.");
        return result;
    }
    private static Instant instant(String text) { try { return text.isBlank() ? null : Instant.parse(text); } catch (RuntimeException invalid) { throw bad("Choose valid dates."); } }
    private static ResponseStatusException bad(String message) { return new ResponseStatusException(HttpStatus.BAD_REQUEST, message); }
}

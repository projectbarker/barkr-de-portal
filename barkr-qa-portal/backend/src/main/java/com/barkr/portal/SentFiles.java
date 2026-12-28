package com.barkr.portal;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.io.IOException;
import java.nio.file.*;
import java.time.Instant;
import java.util.*;

/**
 * Files the portal sent to the source bucket, and which admins have seen them. One small JSON file
 * ({@code runtime/pending/files.json}), replaced atomically on every change.
 *
 * <p>A file sent to a Pending folder is READY, which puts it on the admins' "Ready to push to the database" list, until a
 * Full pipeline or Load only run loads the whole file and marks it LOADED. A file sent to a Final_Dataset folder was
 * already loaded by the run that sent it, so it is LOADED from the start and never on that list. A ready file that is no
 * longer in the bucket as it was sent (removed or replaced outside the portal) is GONE and leaves the list too. Moving a
 * loaded Pending file to Final_Dataset records {@code movedTo} on its Pending entry and {@code movedFrom} on its
 * Final_Dataset entry.
 *
 * <p>{@code runtime/pending/accepted/<run-id>.json} keeps the SOT findings QA accepted on the run that sent a file, which
 * a run checking that file from the bucket applies again.
 */
final class SentFiles {
    /** Loaded and gone entries kept for the folder lists' labels and carried decisions; ready ones are always kept. */
    private static final int LOADED_KEPT = 500;
    private final ObjectMapper json;
    private final Path path;

    SentFiles(ObjectMapper json, Path runtime) { this.json = json; this.path = runtime.resolve("pending").resolve("files.json"); }

    /** Adds a sent file: READY for the admins, unless the entry says the sending run already LOADED it. */
    synchronized void add(ObjectNode entry) throws IOException {
        ObjectNode state = state();
        ObjectNode added = entry.deepCopy();
        if (!added.path("status").asText().equals("LOADED")) added.put("status", "READY");
        state.withArray("entries").add(added);
        trimLoaded(state.withArray("entries"));
        save(state);
    }

    /** Keeps a copy of the accepted-findings snapshot that run {@code runId}'s SOT pass relied on. */
    synchronized void saveAcceptedFindings(String runId, Path snapshot) throws IOException {
        Path target = acceptedPath(runId);
        if (target == null) throw new IOException("Invalid run ID for accepted findings.");
        Files.createDirectories(target.getParent());
        Path temporary = Files.createTempFile(target.getParent(), ".accepted-", ".tmp");
        try {
            Files.copy(snapshot, temporary, StandardCopyOption.REPLACE_EXISTING);
            move(temporary, target);
        } finally { Files.deleteIfExists(temporary); }
    }

    /** The accepted-findings snapshot saved for {@code runId}, or null when there is none. */
    synchronized Path acceptedFindings(String runId) {
        Path saved = acceptedPath(runId);
        return saved != null && Files.isRegularFile(saved, LinkOption.NOFOLLOW_LINKS) ? saved : null;
    }

    /** Null for anything but a run ID, so a stored value can never name a path outside the folder. */
    private Path acceptedPath(String runId) {
        return runId != null && runId.matches("RUN-[A-Za-z0-9-]{1,40}") ? path.resolveSibling("accepted").resolve(runId + ".json") : null;
    }

    /** The newest entry for each object the portal sent. */
    synchronized Map<String, ObjectNode> latestByUri() throws IOException {
        Map<String, ObjectNode> latest = new HashMap<>();
        for (JsonNode entry : state().path("entries")) latest.put(entry.path("uri").asText(), ((ObjectNode) entry).deepCopy());
        return latest;
    }

    /** Files waiting to be loaded, newest first. */
    synchronized List<ObjectNode> ready() throws IOException {
        List<ObjectNode> ready = new ArrayList<>();
        for (JsonNode entry : state().path("entries")) if (entry.path("status").asText().equals("READY")) ready.add(((ObjectNode) entry).deepCopy());
        ready.sort(Comparator.comparing((ObjectNode entry) -> instant(entry.path("sentAt").asText(""))).reversed());
        return ready;
    }

    /** Ready files sent after this admin last opened the notices. */
    synchronized int unread(String user) throws IOException {
        ObjectNode state = state();
        Instant seen = instant(state.path("readAt").path(user).asText(""));
        int unread = 0;
        for (JsonNode entry : state.path("entries")) if (entry.path("status").asText().equals("READY") && instant(entry.path("sentAt").asText("")).isAfter(seen)) unread++;
        return unread;
    }

    synchronized void markRead(String user, Instant at) throws IOException {
        ObjectNode state = state();
        if (!at.isAfter(instant(state.path("readAt").path(user).asText("")))) return;
        state.withObjectProperty("readAt").put(user, at.toString());
        save(state);
    }

    /** Marks the ready entry for this object as loaded by {@code runId}; false when there is none. */
    synchronized boolean markLoaded(String uri, String runId, String by, String at) throws IOException {
        ObjectNode state = state();
        ObjectNode target = null;
        for (JsonNode entry : state.path("entries")) if (entry.path("uri").asText().equals(uri) && entry.path("status").asText().equals("READY")) target = (ObjectNode) entry;
        if (target == null) return false;
        target.put("status", "LOADED").put("loadedRunId", runId).put("loadedBy", by).put("loadedAt", at);
        trimLoaded(state.withArray("entries"));
        save(state);
        return true;
    }

    /** Records that the Pending file {@code pendingUri} is gone and its records' file is {@code finalUri} (either entry may be missing). */
    synchronized void markMoved(String pendingUri, String finalUri, String by, String at) throws IOException {
        ObjectNode state = state(), pending = null, done = null;
        for (JsonNode entry : state.path("entries")) {
            if (entry.path("uri").asText().equals(pendingUri)) pending = (ObjectNode) entry;
            if (entry.path("uri").asText().equals(finalUri)) done = (ObjectNode) entry;
        }
        if (pending == null && done == null) return;
        if (pending != null) pending.put("movedTo", finalUri).put("movedBy", by).put("movedAt", at);
        if (done != null) done.put("movedFrom", pendingUri);
        save(state);
    }

    /**
     * Takes a ready file off the admins' list because the bucket no longer holds it as sent: {@code reason} is "removed"
     * (no such file) or "replaced" (another generation under that name). False when it is not ready any more.
     */
    synchronized boolean markGone(String uri, long generation, String reason, String at) throws IOException {
        ObjectNode state = state();
        ObjectNode target = null;
        for (JsonNode entry : state.path("entries"))
            if (entry.path("uri").asText().equals(uri) && entry.path("generation").asLong() == generation && entry.path("status").asText().equals("READY")) target = (ObjectNode) entry;
        if (target == null) return false;
        target.put("status", "GONE").put("goneReason", reason).put("goneAt", at);
        trimLoaded(state.withArray("entries"));
        save(state);
        return true;
    }

    private static void trimLoaded(ArrayNode entries) {
        int finished = 0;
        for (JsonNode entry : entries) if (!entry.path("status").asText().equals("READY")) finished++;
        for (Iterator<JsonNode> oldest = entries.iterator(); finished > LOADED_KEPT && oldest.hasNext(); ) {
            if (!oldest.next().path("status").asText().equals("READY")) { oldest.remove(); finished--; }
        }
    }

    /** Instant strings differ in length (trailing zeros are dropped), so they are compared as instants, not text. */
    private static Instant instant(String value) {
        try { return Instant.parse(value); } catch (RuntimeException unset) { return Instant.EPOCH; }
    }

    private ObjectNode state() throws IOException {
        if (Files.isSymbolicLink(path)) throw new IOException("Invalid sent files state path.");
        if (Files.isRegularFile(path) && json.readTree(path.toFile()) instanceof ObjectNode state) return state;
        ObjectNode state = json.createObjectNode().put("format", 1);
        state.putArray("entries");
        state.putObject("readAt");
        return state;
    }

    private void save(ObjectNode state) throws IOException {
        Files.createDirectories(path.getParent());
        Path temporary = Files.createTempFile(path.getParent(), ".files-", ".tmp");
        try {
            json.writerWithDefaultPrettyPrinter().writeValue(temporary.toFile(), state);
            move(temporary, path);
        } finally { Files.deleteIfExists(temporary); }
    }

    private static void move(Path temporary, Path target) throws IOException {
        for (int attempt = 0; ; attempt++) {
            try { Files.move(temporary, target, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE); return; }
            catch (FileSystemException locked) {
                // Windows briefly locks a file that is being read; the Cloud Storage mount never does.
                if (attempt >= 4 || locked instanceof AtomicMoveNotSupportedException) throw locked;
                try { Thread.sleep(15L << attempt); }
                catch (InterruptedException interrupted) { Thread.currentThread().interrupt(); throw new IOException("Saving the sent files state was interrupted.", interrupted); }
            }
        }
    }
}

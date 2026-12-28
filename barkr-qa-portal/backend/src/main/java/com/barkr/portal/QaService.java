package com.barkr.portal;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.annotation.PreDestroy;
import org.apache.commons.csv.CSVFormat;
import org.apache.commons.csv.CSVParser;
import org.apache.commons.csv.CSVRecord;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.multipart.MultipartFile;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.MessageDigest;
import java.time.Duration;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.*;
import java.util.stream.Stream;

@Service
public class QaService {
    static final Set<String> ASSETS = Set.of("all", "artwork", "watch", "card", "jewelry", "jet", "car", "memorabilia", "gpu");
    static final Set<String> TERMINAL = Set.of("PASSED", "FAILED", "WARNING", "CANCELLED");
    /** The bridge's saved SOT pass; only a run that has one can skip SOT validation when it resumes. */
    static final String SOT_RESULT = "sot_gate.json";
    static final String ACTIVE_RUN = "Another QA run is active. Wait for it to finish or cancel it.";
    /** Existing-file ids of Pending files start with this; Final_Dataset ids are the bare digest they always were. */
    static final String PENDING_SOURCE = "pending-";
    private final Path project, runtime, bridge;
    private final String python;
    private final long timeout;
    private final long maxUploadMb;
    private final ObjectMapper json;
    private final ListingPreview listings;
    private final RunStateStore stateStore;
    private final IssueIgnoreStore issueIgnores;
    private final SentFiles sentFiles;
    /** Runs whose file is being sent to Pending right now, so a second click cannot send it twice. */
    /** Runs whose file is being sent to the bucket right now. */
    private final Set<String> bucketSends = new HashSet<>();
    /** When each ready Pending file was last looked up in the bucket, so the bell's refreshes cost at most one lookup a minute each. */
    private final Map<String, Long> readyChecked = new ConcurrentHashMap<>();
    private static final long READY_CHECK_MILLIS = 60_000;
    private final Map<String, ObjectNode> runs = new LinkedHashMap<>();
    private final Map<String, Path> reportPaths = new ConcurrentHashMap<>();
    private final Map<String, String> reportRuns = new ConcurrentHashMap<>();
    private final Map<String, Path> nativeReportSources = new ConcurrentHashMap<>();
    private final Map<String, Path> reportJsonSources = new ConcurrentHashMap<>();
    private final Map<String, String> reportNames = new ConcurrentHashMap<>();
    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final ScheduledExecutorService timer = Executors.newSingleThreadScheduledExecutor();
    private Process process;
    private String activeId;
    /** Set by close(): the worker then leaves the interrupted run for the next start to record. Guarded by this. */
    private boolean closing;
    /** Hosted mode: the deployment owns the database connection and mapping files, so the portal shows them read-only. */
    private volatile boolean managedConfig;
    /** Existing files on the Run page. Absent only in unit tests that build the service by hand. */
    private SourceBucket sourceBucket;

    public QaService(ObjectMapper json, @Value("${portal.project-dir}") String project,
            @Value("${portal.runtime-dir}") String runtime, @Value("${portal.bridge}") String bridge,
            @Value("${portal.python}") String python, @Value("${portal.timeout-seconds}") long timeout,
            @Value("${portal.max-upload-mb:1024}") long maxUploadMb) throws IOException {
        this.json = json;
        this.stateStore = new RunStateStore(json);
        this.project = Path.of(project).toAbsolutePath().normalize();
        this.runtime = Path.of(runtime).toAbsolutePath().normalize();
        this.issueIgnores = new IssueIgnoreStore(json, this.runtime);
        this.sentFiles = new SentFiles(json, this.runtime);
        this.listings = new ListingPreview(json, this.runtime);
        this.bridge = Path.of(bridge).toAbsolutePath().normalize();
        Path virtualenv = this.bridge.getParent().getParent().resolve(".venv");
        Path localPython = virtualenv.resolve("Scripts/python.exe");
        if (!Files.isRegularFile(localPython)) localPython = virtualenv.resolve("bin/python");
        this.python = python.equals("python") && Files.isRegularFile(localPython) ? localPython.toString() : python;
        this.timeout = timeout;
        if (maxUploadMb <= 0) throw new IllegalArgumentException("Upload limit must be positive.");
        this.maxUploadMb = maxUploadMb;
        Files.createDirectories(this.runtime);
        try (Stream<Path> dirs = Files.list(this.runtime)) {
            for (Path dir : dirs.filter(Files::isDirectory).toList()) {
                try {
                    ObjectNode run = stateStore.read(dir);
                    if (!recoverCompletedLoad(run, dir) && !TERMINAL.contains(run.path("status").asText())) {
                        run.put("status", "FAILED");
                        run.put("error", "The portal stopped before this execution completed. Start a new run.");
                        run.put("completedAt", Instant.now().toString());
                        finishStages(run, "FAILED");
                    }
                    runs.put(run.path("id").asText(), run);
                    refreshDatabaseLabel(run);
                    persistQuietly(run);
                } catch (Exception ignored) { /* An unreadable state cannot be treated as a completed run. */ }
            }
        }
    }

    @Value("${portal.managed-config:false}")
    void setManagedConfig(boolean managedConfig) { this.managedConfig = managedConfig; }
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    void setSourceBucket(SourceBucket sourceBucket) { this.sourceBucket = sourceBucket; }
    boolean managedConfig() { return managedConfig; }

    public synchronized ObjectNode health() {
        // runActive is what the deploy script waits on, so a release never interrupts a database load.
        return json.createObjectNode().put("status", "UP").put("engineAvailable", Files.isRegularFile(project.resolve("main.py")))
                .put("bridgeAvailable", Files.isRegularFile(bridge)).put("maxUploadMB", maxUploadMb).put("activeRun", activeId)
                .put("runActive", activeId != null).put("access", "Local workspace");
    }

    public synchronized List<ObjectNode> listRuns() {
        return runs.values().stream().filter(RunVisibility::canView).sorted(Comparator.comparing((ObjectNode r) -> r.path("startedAt").asText()).reversed())
                .map(r -> { ObjectNode copy = runDetails(r.path("id").asText()); copy.remove("logs"); return copy; }).toList();
    }

    public synchronized ObjectNode getRun(String id) { return requireRun(id).deepCopy(); }

    public synchronized ObjectNode visibleHealth() {
        ObjectNode result = health();
        if (!RunVisibility.signedIn() || (activeId != null && !RunVisibility.canView(runs.get(activeId)))) result.putNull("activeRun");
        return result;
    }

    /** Missing and inaccessible runs have no mode usable by request authorization. */
    public synchronized String runModeForAuthorization(String id) {
        ObjectNode run = runs.get(id);
        return run != null && RunVisibility.canView(run) ? run.path("mode").asText() : "";
    }

    /**
     * What a run means for the person reading it. The stored status stays as it is (history, API and reports use it);
     * a FAILED run is split into checks that finished and found problems, and an execution that stopped with an error.
     */
    static String outcome(JsonNode run) {
        return switch (run.path("status").asText()) {
            case "PASSED" -> "passed";
            case "WARNING" -> "warning";
            case "CANCELLED" -> "cancelled";
            case "FAILED" -> run.path("error").asText("").isBlank() ? "findings" : "stopped";
            default -> "running";
        };
    }

    /** Failed and cancelled runs say whether, and where, they can resume. */
    public synchronized ObjectNode runDetails(String id) {
        ObjectNode run = getRun(id);
        run.put("outcome", outcome(run));
        if (!TERMINAL.contains(run.path("status").asText())) {
            String worker = run.path("status").asText().equals("QUEUED") ? "QUEUED"
                    : id.equals(activeId) && process != null ? (process.isAlive() ? "RUNNING" : "FINALIZING") : "UNKNOWN";
            run.putObject("live").put("workerState", worker).put("checkedAt", Instant.now().toString());
        }
        ObjectNode offer = sendOffer(run);
        if (offer != null) run.set("sendOffer", offer);
        if (run.path("pending").isObject()) {
            // The run recorded the entry when it sent the file; a later load marks the shared entry, so show that one.
            try {
                ObjectNode current = sentFiles.latestByUri().get(run.path("pending").path("uri").asText());
                if (current != null && current.path("runId").asText().equals(id)) run.set("pending", current);
            } catch (IOException unreadable) { /* The run keeps the entry it recorded. */ }
        }
        if (stopped(run)) {
            ResumePoint point = resumePoint(run);
            ObjectNode resume = run.putObject("resume").put("available", point.stage() != null);
            if (point.stage() != null) resume.put("stage", point.stage()).put("label", stageLabel(run, point.stage()));
            else resume.put("reason", point.reason());
        }
        return run;
    }

    /** Both failed checks and interrupted execution can be retried from a valid checkpoint. */
    static boolean stopped(JsonNode run) {
        String status = run.path("status").asText();
        return status.equals("CANCELLED") || status.equals("FAILED");
    }

    private record ResumePoint(String stage, String reason) {
        static ResumePoint unavailable(String reason) { return new ResumePoint(null, reason); }
    }

    /** Resuming keeps only a completed SOT validation; every later stage runs again in the same run. */
    private ResumePoint resumePoint(ObjectNode run) {
        String id = run.path("id").asText(), mode = run.path("mode").asText();
        if (!stopped(run)) return ResumePoint.unavailable("Only a failed or cancelled run can be resumed.");
        if (mode.equals("load")) return ResumePoint.unavailable("Direct loading has no finished stage to keep. Rerun it from the start; records that were already loaded are skipped.");
        if (!Set.of("check", "input").contains(mode)) return ResumePoint.unavailable("Database QA has no finished stage to keep. Rerun it from the start.");
        Map<String, String> stages = new HashMap<>();
        for (JsonNode stage : run.path("stages")) stages.put(stage.path("id").asText(), stage.path("status").asText());
        if (!Set.of("PASSED", "WARNING").contains(stages.getOrDefault("sot", ""))) return ResumePoint.unavailable("SOT validation did not complete. Select 'Rerun from start' to try again.");
        Path dir = runtime.resolve(id);
        if (!Files.isRegularFile(dir.resolve("artifacts").resolve(SOT_RESULT), LinkOption.NOFOLLOW_LINKS))
            return ResumePoint.unavailable("This run has no reusable SOT result: it started before resuming was available, or its source or SOT rules changed. Rerun it from the start.");
        try { if (retainedInput(id) == null) return ResumePoint.unavailable("The retained source file is unavailable."); }
        catch (IOException unreadable) { return ResumePoint.unavailable("The retained source file could not be read."); }
        if (Files.exists(dir.resolve("review/draft.json"))) return ResumePoint.unavailable("This run has saved corrections. Rerun it from QA Review to check them.");
        return new ResumePoint(mode.equals("check") && !stages.getOrDefault("push", "").equals("PASSED") ? "push" : "qa", null);
    }

    private static String stageLabel(JsonNode run, String stageId) {
        for (JsonNode stage : run.path("stages")) if (stage.path("id").asText().equals(stageId)) return stage.path("label").asText(stageId);
        return stageId;
    }

    private Path retainedInput(String id) throws IOException {
        Path directory = runtime.resolve(id).resolve("input");
        if (!Files.isDirectory(directory, LinkOption.NOFOLLOW_LINKS)) return null;
        try (Stream<Path> paths = Files.list(directory)) {
            return paths.filter(p -> p.toString().toLowerCase(Locale.ROOT).endsWith(".json") && Files.isRegularFile(p, LinkOption.NOFOLLOW_LINKS)).findFirst().orElse(null);
        }
    }

    /**
     * Continue a stopped run in place: SOT validation is reused (the bridge first proves its source, rules and checker
     * are unchanged) and every stage from the stopped one runs again. The loader skips JSON IDs that are already loaded.
     */
    @org.springframework.security.access.prepost.PreAuthorize("@pipelineAccess.mayRun(@qaService.runModeForAuthorization(#id), authentication)")
    public synchronized ObjectNode resume(String id) throws IOException {
        ObjectNode run = requireRun(id);
        ActivityLog.run(run);
        if (!TERMINAL.contains(run.path("status").asText())) throw error(HttpStatus.CONFLICT, "This run is still active.");
        ResumePoint point = resumePoint(run);
        if (point.stage() == null) throw error(HttpStatus.CONFLICT, point.reason());
        if (activeId != null) throw error(HttpStatus.CONFLICT, ACTIVE_RUN);
        if (!Files.isRegularFile(project.resolve("main.py")) || !Files.isRegularFile(bridge)) throw error(HttpStatus.SERVICE_UNAVAILABLE, "The QA engine or bridge could not be found. Check server configuration.");
        Path input = retainedInput(id);
        // A review built from the stopped attempt would describe results this attempt replaces.
        Path review = runtime.resolve(id).resolve("review");
        for (String name : List.of("index.json", "legacy-origins-v1.json")) Files.deleteIfExists(review.resolve(name));
        String now = Instant.now().toString(), label = stageLabel(run, point.stage());
        ObjectNode resumed = run.deepCopy();
        ObjectNode attempt = resumed.withArray("resumes").addObject().put("at", now).put("stage", point.stage())
                .put("previousStatus", run.path("status").asText());
        if (run.hasNonNull("completedAt")) attempt.put("previousCompletedAt", run.path("completedAt").asText());
        if (run.hasNonNull("error")) attempt.put("previousError", run.path("error").asText());
        boolean reached = false;
        for (JsonNode node : resumed.withArray("stages")) {
            ObjectNode stage = (ObjectNode) node;
            reached |= stage.path("id").asText().equals(point.stage());
            // Record selection is repeated from the retained source, so validation runs again too.
            if (reached || stage.path("id").asText().equals("validation")) { stage.put("status", "PENDING"); stage.remove(List.of("message", "startedAt", "completedAt")); }
        }
        resumed.remove(List.of("error", "completedAt", "recoveredFromReports", "progress", "lastProgressAt", "lastEventAt"));
        resumed.put("status", "QUEUED").put("resumedAt", now).put("listingCountKnown", false);
        resumed.set("counts", json.createObjectNode().put("records", 0).put("checks", 0).put("passed", 0).put("failed", 0).put("warnings", 0));
        log(resumed, "Resuming from " + label + " after the earlier attempt " + (run.path("status").asText().equals("CANCELLED") ? "was cancelled" : "stopped")
                + ". SOT validation is reused only if the source file, SOT rules and checker are unchanged" + (point.stage().equals("push") ? "; records that are already loaded are skipped." : "."));
        persist(resumed); // If the new state cannot be saved, the stopped run stays as it was.
        ActivityLog.detail("stage", point.stage());
        runs.put(id, resumed);
        activeId = id;
        Integer limit = resumed.has("limit") ? resumed.path("limit").asInt() : null;
        boolean balanced = resumed.path("balanced").asBoolean();
        executor.submit(() -> execute(id, input, limit, balanced, point.stage()));
        return resumed.deepCopy();
    }

    synchronized Path runDirectory(String id) { requireRun(id); return runtime.resolve(id); }
    String pythonCommand() { return python; }
    Path projectDirectory() { return project; }
    Path runtimeDirectory() { return runtime; }
    IssueIgnoreStore.Snapshot ignoredIssues(String id) throws IOException {
        Path nativeSource = runDirectory(id).resolve("artifacts/sot_report_original_issues.json");
        return Files.isRegularFile(nativeSource) ? issueIgnores.read(id, new NativeQaReport(json).version(nativeSource)) : new IssueIgnoreStore.Snapshot(Set.of(), 0);
    }
    Path reviewTool() { return bridge.resolveSibling("review_tools.py"); }

    @org.springframework.security.access.prepost.PreAuthorize("@pipelineAccess.mayRun(@qaService.runModeForAuthorization(#id), authentication)")
    public synchronized ObjectNode replay(String id, Path correctedInput, int revision) throws IOException {
        ObjectNode parent = requireRun(id);
        ActivityLog.run(parent);
        if (!TERMINAL.contains(parent.path("status").asText())) throw error(HttpStatus.CONFLICT, "Wait for this run to finish before rerunning it.");
        String mode = parent.path("mode").asText();
        Path input = correctedInput;
        if (!mode.equals("database") && input == null) {
            try (Stream<Path> paths = Files.list(runtime.resolve(id).resolve("input"))) {
                input = paths.filter(p -> p.toString().toLowerCase(Locale.ROOT).endsWith(".json") && Files.isRegularFile(p)).findFirst().orElseThrow(() -> error(HttpStatus.NOT_FOUND, "The retained source file is unavailable."));
            }
        }
        if (input != null && (!input.toRealPath().startsWith(runtime.resolve(id).toRealPath()) || Files.isSymbolicLink(input))) throw error(HttpStatus.BAD_REQUEST, "Invalid corrected source file.");
        Path selection = runtime.resolve(id).resolve("artifacts/selection.json");
        if (mode.equals("database") && !Files.isRegularFile(selection)) {
            Path evidence = runtime.resolve(id).resolve("artifacts/evidence.json");
            if (Files.isRegularFile(evidence)) {
                LinkedHashMap<String, ObjectNode> selected = new LinkedHashMap<>();
                for (JsonNode row : json.readTree(evidence.toFile()).path("rows")) {
                    if (!row.path("json_id").isMissingNode() && !row.path("json_id").isNull() && !row.path("asset_type").asText().isBlank()) {
                        String key = row.path("json_id").asText() + ":" + row.path("asset_type").asText();
                        selected.putIfAbsent(key, json.createObjectNode().put("ID", row.path("json_id").asText()).put("asset_type", row.path("asset_type").asText()));
                    }
                }
                if (!selected.isEmpty()) { ObjectNode snapshot = json.createObjectNode(); snapshot.set("records", json.valueToTree(selected.values())); json.writeValue(selection.toFile(), snapshot); }
            }
        }
        IssueIgnoreStore.Snapshot accepted = ignoredIssues(id);
        Path acceptedSnapshot = accepted.ignored().isEmpty() ? null : new NativeQaReport(json).acceptedJson(
                runtime.resolve(id).resolve("artifacts/sot_report_original_issues.json"), accepted.ignored());
        ObjectNode created = create(mode, parent.path("asset").asText(), null, input == null ? null : new PathUpload(input), parent.has("limit") ? parent.path("limit").asInt() : null, parent.path("balanced").asBoolean());
        ObjectNode child = requireRun(created.path("id").asText());
        if (acceptedSnapshot != null) {
            try {
                Path review = runtime.resolve(child.path("id").asText()).resolve("review");
                Files.createDirectories(review);
                Files.copy(acceptedSnapshot, review.resolve("inherited-ignores.json"));
            } catch (IOException failure) {
                fail(child, "Unable to retain the accepted findings for this rerun.");
                persist(child);
                throw failure;
            }
            child.put("inheritedIgnoreCount", accepted.ignored().size()).put("parentIgnoreVersion", accepted.version());
            log(child, "Carrying forward " + accepted.ignored().size() + " accepted finding groups from " + id + "; other findings remain active.");
        }
        if (parent.has("selectedRows")) {
            child.set("selectedRows", parent.path("selectedRows").deepCopy());
            json.writeValue(runtime.resolve(child.path("id").asText()).resolve("listing_rows.json").toFile(), child.path("selectedRows"));
        }
        child.put("parentRunId", id).put("rootRunId", parent.path("rootRunId").asText(id)).put("attempt", parent.path("attempt").asInt(1) + 1).put("correctionRevision", revision);
        if (mode.equals("database") && Files.isRegularFile(selection)) {
            Files.copy(selection, runtime.resolve(child.path("id").asText()).resolve("selection.json"));
            child.put("replaySelection", true);
        }
        parent.withArray("rerunIds").add(child.path("id").asText());
        log(child, "Revalidation of " + id + (revision > 0 ? ", correction revision " + revision : ""));
        persist(parent);
        persist(child);
        ActivityLog.run(child);
        return child.deepCopy();
    }

    private static class PathUpload implements MultipartFile {
        private final Path path;
        PathUpload(Path path) { this.path = path; }
        public String getName() { return "file"; }
        public String getOriginalFilename() { return path.getFileName().toString(); }
        public String getContentType() { return "application/json"; }
        public boolean isEmpty() { return getSize() == 0; }
        public long getSize() { try { return Files.size(path); } catch (IOException e) { throw new UncheckedIOException(e); } }
        public byte[] getBytes() throws IOException { return Files.readAllBytes(path); }
        public InputStream getInputStream() throws IOException { return Files.newInputStream(path); }
        public void transferTo(File destination) throws IOException { Files.copy(path, destination.toPath(), StandardCopyOption.REPLACE_EXISTING); }
    }

    private synchronized ObjectNode requireRun(String id) {
        ObjectNode run = runs.get(id);
        if (run == null || !RunVisibility.canView(run)) throw error(HttpStatus.NOT_FOUND, "Run not found.");
        return run;
    }

    private static ResponseStatusException error(HttpStatus status, String message) { return new ResponseStatusException(status, message); }

    /** "Existing files": one folder of the source bucket. Its files have no recorded owner, so only admins may list or use them. */
    private List<SourceBucket.SourceObject> sourceObjects(String folder) {
        if (!RunVisibility.canViewUnowned()) return List.of();
        if (sourceBucket == null) throw error(HttpStatus.CONFLICT, "Existing files are not configured on this portal.");
        return sourceBucket.list(folder);
    }

    static String sourceId(SourceBucket.SourceObject object) {
        return (object.folder().equals(SourceBucket.PENDING) ? PENDING_SOURCE : "") + digest(object.name());
    }

    private SourceBucket.SourceObject sourceObject(String sourceId) {
        String folder = sourceId.startsWith(PENDING_SOURCE) ? SourceBucket.PENDING : SourceBucket.FINAL;
        for (var object : sourceObjects(folder)) if (sourceId(object).equals(sourceId)) return object;
        throw error(HttpStatus.BAD_REQUEST, "The selected file is unavailable. Refresh Existing files and choose it again.");
    }

    public List<ObjectNode> sources(String mode) throws IOException { return sources(mode, "final"); }

    /** {@code folder} is "final" (Final_Dataset) or "pending"; a file the portal sent carries who sent it, the run that verified it and whether it is loaded. */
    public List<ObjectNode> sources(String mode, String folder) throws IOException {
        if (!Set.of("load", "input", "check").contains(mode)) throw error(HttpStatus.BAD_REQUEST, "Unknown source mode.");
        String bucketFolder = switch (folder) {
            case "final" -> SourceBucket.FINAL;
            case "pending" -> SourceBucket.PENDING;
            default -> throw error(HttpStatus.BAD_REQUEST, "Unknown source folder.");
        };
        List<SourceBucket.SourceObject> objects = sourceObjects(bucketFolder);
        if (bucketFolder.equals(SourceBucket.PENDING) && RunVisibility.canViewUnowned()) {
            // The whole Pending listing is at hand: a ready file missing from it, or listed as another generation, is looked
            // up by itself (a file sent while the listing ran is not in it), and leaves the bell's list if it is gone.
            Map<String, Long> listed = new HashMap<>();
            for (var object : objects) listed.put(sourceBucket.uri(object), object.generation());
            for (ObjectNode entry : sentFiles.ready())
                if (!Objects.equals(listed.get(entry.path("uri").asText()), entry.path("generation").asLong())) checkReady(entry);
        }
        Map<String, ObjectNode> sent = objects.isEmpty() ? Map.of() : sentFiles.latestByUri();
        List<ObjectNode> result = new ArrayList<>();
        for (var object : objects) {
            String uri = sourceBucket.uri(object);
            ObjectNode source = json.createObjectNode().put("id", sourceId(object)).put("name", object.fileName())
                    .put("asset", object.asset()).put("uri", uri).put("bytes", object.bytes()).put("updated", object.updated());
            ObjectNode entry = sent.get(uri);
            // A file replaced in the bucket since the portal sent it is not the file that was verified.
            if (entry != null && entry.path("generation").asLong() == object.generation()) source.set("sent", entry);
            result.add(source);
        }
        return result;
    }

    private static String stageStatus(JsonNode run, String stageId) {
        for (JsonNode stage : run.path("stages")) if (stage.path("id").asText().equals(stageId)) return stage.path("status").asText();
        return "";
    }

    private static boolean fromPending(JsonNode run) { return run.path("sourceUri").asText("").contains("/" + SourceBucket.PENDING + "/"); }
    private static boolean fromFinalDataset(JsonNode run) { return run.path("sourceUri").asText("").contains("/" + SourceBucket.FINAL + "/"); }
    private static String folderOf(String uri) { return uri.contains("/" + SourceBucket.FINAL + "/") ? SourceBucket.FINAL : SourceBucket.PENDING; }

    /** A Full pipeline or Load only run that pushed every record of its file: no listing limit or selection, and the push passed. */
    private static boolean loadedWholeFile(JsonNode run) {
        return Set.of("check", "load").contains(run.path("mode").asText()) && !run.has("limit") && !run.has("selectedRows")
                && stageStatus(run, "push").equals("PASSED");
    }

    /** The entry for the Pending file this run started from, or null when the portal did not send that file there. */
    private ObjectNode sentPendingEntry(JsonNode run) {
        if (!fromPending(run)) return null;
        try { return sentFiles.latestByUri().get(run.path("sourceUri").asText()); }
        catch (IOException unreadable) { return null; }
    }

    /**
     * Where this finished run's file can go in the source bucket, or why it cannot. Pending holds files that passed SOT and
     * wait for an admin to push them; Final_Dataset holds files already in the database.
     * <ul>
     * <li>Final_Dataset: a run that loaded every record of a file that passed SOT. That is a Full pipeline run, or a Full
     *     pipeline or Load only run on a file the portal sent to Pending (Load only checks no SOT, so it relies on the SOT
     *     pass recorded when the file was sent, and only for the same bytes). A file from Pending is moved
     *     ({@code fromPending}): added to Final_Dataset, then removed from Pending. The offer stays until both are done,
     *     so a move whose removal failed can be finished ({@code finalUri} names the copy already made).</li>
     * <li>Pending: a SOT &amp; JSON QA or Full pipeline run whose SOT passed (warnings allowed, the same gate as loading)
     *     but that did not load every record.</li>
     * </ul>
     * A file goes to one asset type's folder, so it must hold one asset type. Null when the run is not one that could be
     * sent: still running, SOT did not pass, a Load only run of any other file, or already sent (and, from Pending, moved).
     */
    private ObjectNode sendOffer(ObjectNode run) {
        String mode = run.path("mode").asText();
        if (!TERMINAL.contains(run.path("status").asText()) || run.has("pending")) return null;
        boolean loaded = loadedWholeFile(run);
        // Sent, or moved: its copy is in Final_Dataset and the Pending file was dealt with.
        if (run.has("finalDataset") && (run.has("pendingCopy") || !fromPending(run))) return null;
        ObjectNode verified = null;
        if (mode.equals("load")) {
            verified = loaded ? sentPendingEntry(run) : null;
            if (verified == null) return null;
        } else if (!Set.of("input", "check").contains(mode) || !Set.of("PASSED", "WARNING").contains(stageStatus(run, "sot"))) return null;
        String folder = loaded ? SourceBucket.FINAL : SourceBucket.PENDING, reason = null, asset = null;
        if (fromFinalDataset(run)) reason = "This file came from a Final_Dataset folder, which holds the files already in the database.";
        else if (!loaded && fromPending(run)) reason = "This file came from a Pending folder, so it is already there.";
        else if (sourceBucket == null) reason = "Cloud Storage is not configured on this portal.";
        else if (verified != null) {
            if (!verified.path("fileSha256").asText().equals(run.path("fileSha256").asText()))
                reason = "This file changed since " + verified.path("runId").asText() + " sent it to Pending, so the SOT result recorded then does not apply to it.";
            else asset = verified.path("asset").asText();
        }
        else if (!run.path("fileAssets").isObject()) reason = "This run started before the portal recorded each file's asset types. Rerun it to send the file to " + folder + ".";
        else {
            List<String> assets = new ArrayList<>();
            long unknown = 0;
            for (var entry : run.path("fileAssets").properties()) {
                if (entry.getKey().equals("unknown")) unknown += entry.getValue().asLong();
                else if (entry.getValue().asLong() > 0) assets.add(entry.getKey());
            }
            if (unknown > 0) reason = unknown + (unknown == 1 ? " record has" : " records have") + " no supported asset_type, so the file has no " + folder + " folder. Correct asset_type and check the file again.";
            else if (assets.isEmpty()) reason = "The file has no records to load.";
            else if (assets.size() > 1) reason = "The file holds " + String.join(", ", assets) + " records, and each " + folder + " folder holds one asset type. Split the file by asset type and check each part.";
            else asset = assets.get(0);
        }
        ObjectNode offer = json.createObjectNode().put("available", asset != null).put("target", folder);
        if (asset == null) return offer.put("reason", reason);
        offer.put("asset", asset).put("folder", sourceBucket.folderUri(asset, folder));
        if (folder.equals(SourceBucket.FINAL) && fromPending(run)) {
            offer.put("fromPending", true).put("pendingUri", run.path("sourceUri").asText());
            if (run.has("finalDataset")) offer.put("finalUri", run.path("finalDataset").path("uri").asText());
        }
        return offer;
    }

    /** Sends a file whose SOT validation passed, but that is not yet fully loaded, to its asset type's Pending folder; the admins are notified. */
    @org.springframework.security.access.prepost.PreAuthorize("@pipelineAccess.mayRun(@qaService.runModeForAuthorization(#id), authentication)")
    public ObjectNode sendToPending(String id) throws IOException { return send(id, SourceBucket.PENDING); }

    /**
     * Sends a file that passed SOT and whose every record this run loaded to its asset type's Final_Dataset folder. A file
     * that came from Pending is moved: added to Final_Dataset, then removed from Pending.
     */
    @org.springframework.security.access.prepost.PreAuthorize("@pipelineAccess.mayRun(@qaService.runModeForAuthorization(#id), authentication)")
    public ObjectNode sendToFinalDataset(String id) throws IOException { return send(id, SourceBucket.FINAL); }

    /**
     * Adds the run's own copy of its file (the bytes SOT validated, unchanged) to {@code <Asset>/<folder>/}, the folder
     * {@link #sendOffer} names. An object already there is never replaced: a name that is taken gets the run ID added. The
     * upload runs outside the service lock, so it never holds up other requests.
     *
     * <p>When SOT passed only because QA accepted findings (Ignore, carried into a rerun or from the Pending entry), those
     * decisions go with the file, so a run that checks it from the bucket applies the same ones.
     */
    private ObjectNode send(String id, String folder) throws IOException {
        String asset, sha256, pendingUri, earlierCopy, by = RunVisibility.signedIn() ? RunVisibility.authentication().getName() : "";
        Path input, accepted;
        ObjectNode verified, carried;
        boolean moving;
        synchronized (this) {
            ObjectNode run = requireRun(id);
            ActivityLog.run(run);
            ObjectNode offer = sendOffer(run);
            moving = offer != null && offer.path("fromPending").asBoolean();
            ObjectNode already = run.has("finalDataset") ? (ObjectNode) run.path("finalDataset") : run.has("pending") ? (ObjectNode) run.path("pending") : null;
            // Only an unfinished move goes on after a copy was made.
            if (already != null && !moving) throw error(HttpStatus.CONFLICT, "This file is already in " + already.path("uri").asText() + ".");
            if (offer == null || !offer.path("target").asText().equals(folder)) throw error(HttpStatus.CONFLICT, folder.equals(SourceBucket.PENDING)
                    ? "Only a finished SOT & JSON QA or Full pipeline run whose SOT validation passed, and that did not load every record, can send its file to Pending."
                    : "Only a run that loaded every record of a file whose SOT validation passed can send it to Final_Dataset.");
            if (!offer.path("available").asBoolean()) throw error(HttpStatus.CONFLICT, offer.path("reason").asText());
            input = retainedInput(id);
            if (input == null) throw error(HttpStatus.CONFLICT, "The retained source file is unavailable.");
            pendingUri = run.path("sourceUri").asText("");
            earlierCopy = run.has("finalDataset") ? run.path("finalDataset").path("uri").asText() : null;
            accepted = runtime.resolve(id).resolve("review/inherited-ignores.json");
            if (!run.has("inheritedIgnoreCount")) accepted = null;
            else if (!Files.isRegularFile(accepted, LinkOption.NOFOLLOW_LINKS))
                throw error(HttpStatus.CONFLICT, "The SOT findings QA accepted for this run are unavailable, so a later SOT check of the file would fail. Rerun the file before sending it.");
            // Load only checks no SOT: it relies on the Pending entry, whose recorded SOT result and decisions go along.
            verified = run.path("mode").asText().equals("load") ? sentPendingEntry(run) : null;
            carried = verified != null && verified.path("acceptedFindings").isObject() ? (ObjectNode) verified.path("acceptedFindings") : null;
            if (!bucketSends.add(id)) throw error(HttpStatus.CONFLICT, "This file is being sent to " + folder + ". Refresh the run in a moment.");
            asset = offer.path("asset").asText();
            sha256 = run.path("fileSha256").asText("");
            ActivityLog.detail("asset", asset);
            if (moving) ActivityLog.action("RUN_MOVED_TO_FINAL_DATASET");
        }
        try {
            // The file is always put in Final_Dataset first. A copy this run made before counts only while the bucket
            // still holds it, unchanged; the portal's own records are never taken as proof.
            String finalUri = earlierCopy != null && sourceBucket.holds(sourceBucket.objectName(earlierCopy), input) ? earlierCopy : null;
            if (finalUri == null) {
                if (earlierCopy != null) note(id, earlierCopy + " is no longer in Final_Dataset with the bytes this run loaded, so the file is added again.");
                finalUri = copyToBucket(id, folder, asset, sha256, input, accepted, verified, carried, by);
            }
            // Recorded before the removal: if the removal fails, the run still offers to finish the move.
            if (moving) removePendingCopy(id, pendingUri, finalUri, input, by);
        } finally { synchronized (this) { bucketSends.remove(id); } }
        return runDetails(id);
    }

    private synchronized void note(String id, String message) throws IOException {
        ObjectNode run = runs.get(id);
        log(run, message);
        persist(run);
    }

    /** Adds the run's copy to {@code <Asset>/<folder>/} and records it on the run and in the sent files; returns its URI. */
    private String copyToBucket(String id, String folder, String asset, String sha256, Path input, Path accepted, ObjectNode verified, ObjectNode carried, String by) throws IOException {
        if (sha256.isBlank()) sha256 = fileDigest(input);
        // Kept before the upload: a file in the bucket never lacks the decisions its SOT pass relied on.
        if (accepted != null) sentFiles.saveAcceptedFindings(id, accepted);
        String name = input.getFileName().toString(), runName = name.replaceFirst("(?i)\\.json$", "") + "_" + id + ".json";
        // Final_Dataset holds each loaded file once: a name taken by exactly these bytes is this file, so it is used as it is.
        boolean found = false;
        var object = sourceBucket.add(asset, folder, name, input);
        if (object == null && folder.equals(SourceBucket.FINAL)) found = (object = sourceBucket.same(asset, folder, name, input)) != null;
        if (object == null) object = sourceBucket.add(asset, folder, runName, input);
        if (object == null && folder.equals(SourceBucket.FINAL)) found = (object = sourceBucket.same(asset, folder, runName, input)) != null;
        if (object == null) throw error(HttpStatus.CONFLICT, sourceBucket.folderUri(asset, folder) + " already holds " + name + " and a copy named after this run. Refresh the run to check whether it was sent.");
        synchronized (this) {
            ObjectNode run = runs.get(id);
            long records = 0;
            if (verified != null) records = verified.path("records").asLong();
            else for (JsonNode count : run.path("fileAssets")) records += count.asLong();
            String uri = sourceBucket.uri(object), at = Instant.now().toString();
            ObjectNode sent = json.createObjectNode().put("uri", uri).put("name", object.fileName()).put("asset", asset).put("bytes", object.bytes())
                    .put("generation", object.generation()).put("sourceId", sourceId(object)).put("records", records).put("runId", id)
                    .put("fileSha256", sha256).put("sentBy", by).put("sentAt", at)
                    .put("sotStatus", verified != null ? verified.path("sotStatus").asText() : stageStatus(run, "sot"));
            // The run whose SOT check the file passed, when it is not this one (a Load only run of a Pending file).
            if (verified != null) sent.put("sotRunId", verified.path("sotRunId").asText(verified.path("runId").asText()));
            if (accepted != null) sent.putObject("acceptedFindings").put("groups", run.path("inheritedIgnoreCount").asInt()).put("runId", id);
            else if (carried != null) sent.set("acceptedFindings", carried.deepCopy());
            if (folder.equals(SourceBucket.FINAL)) sent.put("status", "LOADED").put("loadedRunId", id).put("loadedBy", run.path("startedBy").asText(""))
                    .put("loadedAt", run.path("completedAt").asText(at));
            // Already there with the same bytes, not added by this run: sentBy/sentAt record who confirmed it, and when.
            if (found) sent.put("alreadyThere", true);
            sentFiles.add(sent);
            run.set(folder.equals(SourceBucket.FINAL) ? "finalDataset" : "pending", sentFiles.latestByUri().getOrDefault(uri, sent));
            log(run, folder.equals(SourceBucket.PENDING) ? "Sent to " + uri + " for loading. The admins were notified."
                    : found ? uri + " already holds these exact bytes, so it is used and no second copy is added."
                    : (fromPending(run) ? "Copied to " : "Sent to ") + uri + ", with the files already in the database.");
            int groups = sent.path("acceptedFindings").path("groups").asInt();
            if (groups > 0) log(run, "The " + groups + " accepted SOT finding groups go with it: a run that checks it from " + folder + " applies them.");
            persist(run);
            return uri;
        }
    }

    /**
     * The second half of a move: removes the Pending file this run loaded, now that its file is in Final_Dataset
     * ({@code finalUri}). {@link SourceBucket#removePending} removes it only while it holds the bytes this run loaded. When
     * Cloud Storage refuses or does not answer, nothing is recorded, so the run keeps offering to finish the move. A file
     * already gone from Pending (ABSENT) is not an error: the move only had to put it in Final_Dataset.
     */
    private void removePendingCopy(String id, String pendingUri, String finalUri, Path input, String by) throws IOException {
        String name = sourceBucket.objectName(pendingUri);
        if (name == null) throw error(HttpStatus.CONFLICT, pendingUri + " is not in the bucket this portal uses now, so it stays where it is.");
        SourceBucket.Removal removal = sourceBucket.removePending(name, input);
        synchronized (this) {
            ObjectNode run = runs.get(id);
            String at = Instant.now().toString();
            run.putObject("pendingCopy").put("uri", pendingUri).put("finalUri", finalUri).put("status", removal.name()).put("by", by).put("at", at);
            if (removal != SourceBucket.Removal.KEPT) {
                try {
                    sentFiles.markMoved(pendingUri, finalUri, by, at);
                    ObjectNode entry = sentFiles.latestByUri().get(finalUri);
                    if (entry != null && run.has("finalDataset")) run.set("finalDataset", entry);
                } catch (IOException e) { log(run, "The move is done, but the portal's list of sent files could not record it."); }
            }
            log(run, switch (removal) {
                case REMOVED -> "Removed " + pendingUri + ". The file is now in " + finalUri + " only.";
                case ABSENT -> pendingUri + " was already gone from Pending. The file is in " + finalUri + ".";
                case KEPT -> pendingUri + " no longer holds the bytes this run loaded, so it stays in Pending.";
            });
            ActivityLog.detail("pendingCopy", removal.name());
            persist(run);
        }
    }

    /**
     * A run started from a file the portal sent to the bucket applies the SOT findings QA accepted when it was sent, so the
     * file passes SOT as it did then; every other finding stays active. Only for the same bytes: the file's SHA-256 must
     * match the one recorded at sending, so the decisions never attach to a file that was replaced in the bucket.
     */
    private void carrySentDecisions(ObjectNode run, Path dir) throws IOException {
        if (!run.has("sourceUri")) return;
        String uri = run.path("sourceUri").asText();
        ObjectNode entry = sentFiles.latestByUri().get(uri);
        if (entry == null || !entry.path("acceptedFindings").isObject()) return;
        String from = entry.path("acceptedFindings").path("runId").asText(), folder = folderOf(uri);
        if (!entry.path("fileSha256").asText().equals(run.path("fileSha256").asText())) {
            log(run, "This file changed since " + entry.path("runId").asText() + " sent it to " + folder + ", so the SOT findings QA accepted on " + from + " are not applied.");
            return;
        }
        Path snapshot = sentFiles.acceptedFindings(from);
        if (snapshot == null) {
            log(run, "The SOT findings QA accepted on " + from + " are unavailable, so every SOT finding is active.");
            return;
        }
        Path review = dir.resolve("review");
        Files.createDirectories(review);
        Files.copy(snapshot, review.resolve("inherited-ignores.json"));
        int groups = entry.path("acceptedFindings").path("groups").asInt();
        run.put("inheritedIgnoreCount", groups);
        log(run, "Applying the " + groups + " SOT finding groups QA accepted on " + from + ", which this file passed SOT with when it was sent to " + folder + "; other findings remain active.");
    }

    private static String adminName() {
        if (!RunVisibility.signedIn() || !RunVisibility.canViewUnowned()) throw error(HttpStatus.FORBIDDEN, "Only admins see the files waiting in Pending.");
        return RunVisibility.authentication().getName();
    }

    /**
     * Admins: the files waiting in Pending folders, newest first, and how many arrived since this admin last looked. Only
     * files the bucket still holds as they were sent: each is looked up at most once a minute, and one removed or replaced
     * outside the portal leaves the list. When the bucket cannot be reached, the list stays as it was.
     */
    public ObjectNode pendingNotices() throws IOException {
        String admin = adminName();
        if (sourceBucket != null) {
            long now = System.currentTimeMillis();
            for (ObjectNode entry : sentFiles.ready()) {
                Long last = readyChecked.get(entry.path("uri").asText());
                if (last == null || now - last >= READY_CHECK_MILLIS) checkReady(entry);
            }
        }
        ObjectNode result = json.createObjectNode().put("unread", sentFiles.unread(admin));
        ArrayNode items = result.putArray("items");
        sentFiles.ready().forEach(items::add);
        return result;
    }

    /**
     * Looks a ready file up in the bucket and marks it GONE when no file has its name any more, or another generation does.
     * A file in another bucket than the one configured, or a lookup that fails, leaves the entry as it is.
     */
    private void checkReady(ObjectNode entry) throws IOException {
        String uri = entry.path("uri").asText();
        String name = sourceBucket.objectName(uri);
        if (name == null) return;
        readyChecked.put(uri, System.currentTimeMillis());
        Long generation;
        try { generation = sourceBucket.generation(name); }
        catch (RuntimeException unreachable) { return; } // Looked up again on a later refresh.
        if (generation != null && (!entry.has("generation") || generation == entry.path("generation").asLong())) return;
        String reason = generation == null ? "removed" : "replaced";
        if (sentFiles.markGone(uri, entry.path("generation").asLong(), reason, Instant.now().toString()))
            LOG.info("{} is no longer in the bucket as {} sent it ({}), so it left the admins' ready list.", uri, entry.path("runId").asText(), reason);
    }

    public ObjectNode markPendingNoticesRead() throws IOException {
        sentFiles.markRead(adminName(), Instant.now());
        return pendingNotices();
    }

    /**
     * A run that loaded a whole Pending file (no limit or listing selection) takes it off the admins' ready list, but only
     * when it loaded the bytes that were sent: a file replaced in the bucket since then is not the one that was verified.
     */
    private void notePendingLoad(ObjectNode run) {
        if (!fromPending(run) || !loadedWholeFile(run)) return;
        String uri = run.path("sourceUri").asText();
        ObjectNode entry = sentPendingEntry(run);
        if (entry != null && !entry.path("fileSha256").asText().equals(run.path("fileSha256").asText())) {
            log(run, uri + " changed since " + entry.path("runId").asText() + " sent it to Pending, so it is not marked as loaded there.");
            return;
        }
        try {
            if (sentFiles.markLoaded(uri, run.path("id").asText(), run.path("startedBy").asText(""), run.path("completedAt").asText(Instant.now().toString())))
                log(run, "Marked " + uri + " as loaded, so it leaves the admins' ready-to-push list.");
        } catch (IOException e) { log(run, "The data is loaded, but " + uri + " could not be marked as loaded in the portal."); }
    }

    private interface SourceCopyUse<T> { T apply(Path copy) throws IOException; }

    /** Downloads a bucket file to local staging (java.io.tmpdir, like an upload), outside the service lock, and removes it afterwards. */
    private <T> T withSourceCopy(SourceBucket.SourceObject object, SourceCopyUse<T> use) throws IOException {
        validateFileSize(object.bytes());
        Path staging = Files.createTempDirectory("portal-source-");
        try {
            Path copy = staging.resolve(safeName(object.fileName()));
            sourceBucket.download(object, copy);
            return use.apply(copy);
        } finally {
            try (Stream<Path> paths = Files.walk(staging)) { for (Path path : paths.sorted(Comparator.reverseOrder()).toList()) Files.deleteIfExists(path); }
        }
    }

    public ObjectNode previewListings(String mode, String sourceId, MultipartFile file) throws IOException {
        if (!Set.of("load", "input", "check").contains(mode)) throw error(HttpStatus.BAD_REQUEST, "Choose a JSON loading mode.");
        boolean uploaded = file != null && !file.isEmpty();
        boolean existing = sourceId != null && !sourceId.isBlank();
        if (uploaded && existing) throw error(HttpStatus.BAD_REQUEST, "Choose an uploaded file or an existing file.");
        if (!uploaded && !existing) throw error(HttpStatus.BAD_REQUEST, "Select or upload a JSON file.");
        if (existing) {
            var object = sourceObject(sourceId);
            return withSourceCopy(object, copy -> stageListings(copy.getFileName().toString(), Files.newInputStream(copy), sourceBucket.uri(object)));
        }
        validateFileSize(file.getSize());
        return stageListings(safeName(file.getOriginalFilename()), file.getInputStream(), null);
    }

    private ObjectNode stageListings(String name, InputStream source, String sourceUri) throws IOException {
        try (InputStream input = source) {
            ObjectNode metadata = listings.stage(name, input, sourceUri);
            return listings.page(metadata.path("previewId").asText(), "all", "", 1);
        }
    }

    public ObjectNode listingPage(String previewId, String asset, String search, int page) throws IOException { return listings.page(previewId, asset, search, page); }
    public void removeListingPreview(String previewId) throws IOException { listings.remove(previewId); }

    @org.springframework.security.access.prepost.PreAuthorize("@pipelineAccess.mayRun(#mode, authentication)")
    public ObjectNode create(String mode, String asset, String sourceId, MultipartFile file, Integer limit, boolean balanced) throws IOException {
        return create(mode, asset, sourceId, file, limit, balanced, null, null);
    }

    /**
     * Not synchronized: a file chosen from Existing files is downloaded first, outside the service lock, so a large
     * download never holds up other requests. The run itself is created under the lock in {@link #start}.
     */
    @org.springframework.security.access.prepost.PreAuthorize("@pipelineAccess.mayRun(#mode, authentication)")
    public ObjectNode create(String mode, String asset, String sourceId, MultipartFile file, Integer limit, boolean balanced, String previewId, String selectedRows) throws IOException {
        if (!Set.of("load", "input", "check", "database").contains(mode) || !ASSETS.contains(asset)) throw error(HttpStatus.BAD_REQUEST, "Choose a valid pipeline mode and asset type.");
        if (previewId == null && selectedRows != null) throw error(HttpStatus.BAD_REQUEST, "Preview the JSON file before selecting listings.");
        if (limit != null && (limit < 1 || limit > 1000000)) throw error(HttpStatus.BAD_REQUEST, "Listing limit must be between 1 and 1,000,000.");
        if (balanced && (!mode.equals("database") || limit != null)) throw error(HttpStatus.BAD_REQUEST, "Balanced sampling requires Database QA without a listing limit.");
        boolean fromBucket = previewId == null && !mode.equals("database") && sourceId != null && !sourceId.isBlank() && (file == null || file.isEmpty());
        if (!fromBucket) return start(mode, asset, sourceId, file, limit, balanced, previewId, selectedRows, null);
        var object = sourceObject(sourceId);
        synchronized (this) { if (activeId != null) throw error(HttpStatus.CONFLICT, ACTIVE_RUN); }
        return withSourceCopy(object, copy -> start(mode, asset, null, new PathUpload(copy), limit, balanced, null, null, sourceBucket.uri(object)));
    }

    /** Creates and queues a run from an upload, a staged listing preview or a downloaded bucket copy ({@code sourceUri} records which object). */
    private synchronized ObjectNode start(String mode, String asset, String sourceId, MultipartFile file, Integer limit, boolean balanced, String previewId, String selectedRows, String sourceUri) throws IOException {
        ArrayNode selection = null;
        if (previewId != null) {
            if (mode.equals("database") || file != null || (sourceId != null && !sourceId.isBlank())) throw error(HttpStatus.BAD_REQUEST, "Choose the previewed file or another JSON source.");
            if (selectedRows != null) {
                if (limit != null || balanced) throw error(HttpStatus.BAD_REQUEST, "Choose individual listings or a listing limit.");
                selection = listings.validateRows(previewId, asset, selectedRows);
            }
            file = new PathUpload(listings.source(previewId));
            sourceUri = listings.sourceUri(previewId);
        }
        if (activeId != null) throw error(HttpStatus.CONFLICT, ACTIVE_RUN);
        if (!Files.isRegularFile(project.resolve("main.py")) || !Files.isRegularFile(bridge)) throw error(HttpStatus.SERVICE_UNAVAILABLE, "The QA engine or bridge could not be found. Check server configuration.");
        String name = "Database discovery";
        boolean uploaded = file != null && !file.isEmpty();
        if (mode.equals("database") && (uploaded || (sourceId != null && !sourceId.isBlank()))) throw error(HttpStatus.BAD_REQUEST, "Database QA does not accept a JSON file.");
        if (!mode.equals("database")) {
            if (uploaded && sourceId != null && !sourceId.isBlank()) throw error(HttpStatus.BAD_REQUEST, "Choose an uploaded file or an existing file.");
            if (!uploaded) throw error(HttpStatus.BAD_REQUEST, "Select or upload a JSON file.");
            name = safeName(file.getOriginalFilename());
            validateFileSize(file.getSize());
        }
        String id = "RUN-" + UUID.randomUUID().toString().substring(0, 8).toUpperCase();
        Path dir = runtime.resolve(id);
        Files.createDirectories(dir.resolve("artifacts"));
        Path input = null;
        if (!mode.equals("database")) {
            Files.createDirectories(dir.resolve("input"));
            input = dir.resolve("input").resolve(name);
            try (InputStream in = file.getInputStream()) { Files.copy(in, input); }
        }
        ObjectNode run = json.createObjectNode();
        run.put("id", id).put("filename", name).put("mode", mode).put("asset", asset).put("status", "QUEUED")
                .put("startedAt", Instant.now().toString()).put("balanced", balanced);
        // Capture the request's identity before work moves to the pipeline executor.
        RunVisibility.recordStarter(run);
        ActivityLog.run(run);
        if (input != null) run.put("fileBytes", Files.size(input)).put("fileSha256", fileDigest(input));
        if (sourceUri != null) run.put("sourceUri", sourceUri);
        if (limit != null) run.put("limit", limit);
        if (selection != null) {
            run.set("selectedRows", selection);
            json.writeValue(dir.resolve("listing_rows.json").toFile(), selection);
        }
        run.set("counts", json.createObjectNode().put("records", 0).put("checks", 0).put("passed", 0).put("failed", 0).put("warnings", 0));
        run.put("listingCountKnown", false);
        refreshDatabaseLabel(run);
        ArrayNode stages = run.putArray("stages");
        stages.addObject().put("id", "validation").put("label", mode.equals("database") ? "Source configuration" : "JSON file validation").put("status", "PENDING");
        if (!Set.of("load", "database").contains(mode)) stages.addObject().put("id", "sot").put("label", "SOT validation").put("status", "PENDING");
        if (Set.of("load", "check").contains(mode)) stages.addObject().put("id", "push").put("label", "Pushing data to DB").put("status", "PENDING");
        else stages.addObject().put("id", "connection").put("label", "Database connection").put("status", "PENDING");
        if (!mode.equals("load")) stages.addObject().put("id", "qa").put("label", mode.equals("input") ? "Automated JSON QA" : "Automated Database QA").put("status", "PENDING");
        stages.addObject().put("id", "reports").put("label", "CSV report generation").put("status", "PENDING");
        run.putArray("logs");
        if (input != null && Set.of("input", "check").contains(mode)) carrySentDecisions(run, dir);
        runs.put(id, run);
        persist(run);
        activeId = id;
        Path chosenInput = input;
        executor.submit(() -> execute(id, chosenInput, limit, balanced, null));
        return run.deepCopy();
    }

    void validateFileSize(long bytes) {
        if (bytes > maxUploadMb * 1024L * 1024L) throw error(HttpStatus.PAYLOAD_TOO_LARGE, "JSON files must be " + maxUploadMb + " MB or smaller.");
    }

    private static String filenamePart(String value) {
        String part = value.replaceAll("[^a-zA-Z0-9._-]+", "_");
        return part.substring(0, Math.min(80, part.length()));
    }

    static String databaseSourceLabel(ObjectNode run) {
        String asset = run.path("asset").asText("all");
        String database = run.path("databaseName").asText("");
        boolean countKnown = run.path("listingCountKnown").asBoolean(false) || run.path("counts").path("records").asLong() > 0;
        String count = countKnown ? run.path("counts").path("records").asText("0")
                : TERMINAL.contains(run.path("status").asText()) ? "unknown" : "pending";
        return filenamePart(asset.equals("all") ? "all_assets" : asset)
                + (database.isBlank() ? "" : "_" + filenamePart(database))
                + "_" + count + "_listings_dbconnect";
    }

    private static void refreshDatabaseLabel(ObjectNode run) {
        if (run.path("mode").asText().equals("database")) run.put("filename", databaseSourceLabel(run));
    }

    static String reportFilename(ObjectNode run, String artifact) {
        String id = run.path("id").asText();
        if (run.path("mode").asText().equals("database")) return databaseSourceLabel(run) + "_" + id + "_" + artifact;
        return id + "_" + run.path("filename").asText().replaceFirst("(?i)\\.json$", "").replaceAll("[^a-zA-Z0-9._-]", "_") + "_" + artifact;
    }

    static String safeName(String name) {
        String base = name == null ? "upload.json" : name.replace('\\', '/');
        base = base.substring(base.lastIndexOf('/') + 1).replaceAll("[^a-zA-Z0-9._-]", "_");
        if (base.length() > 180 || !base.toLowerCase().endsWith(".json") || base.equals(".json")) throw error(HttpStatus.BAD_REQUEST, "Choose a JSON filename of 180 characters or fewer.");
        return base;
    }

    private void execute(String id, Path input, Integer limit, boolean balanced, String resumeFrom) {
        ScheduledFuture<?> deadline = null;
        try {
            List<String> args;
            synchronized (this) {
                ObjectNode run = requireRun(id);
                if (closing || TERMINAL.contains(run.path("status").asText())) return;
                run.put("status", "RUNNING");
                args = new ArrayList<>(List.of(python, "-u", bridge.toString(), "--project", project.toString(), "--output", runtime.resolve(id).resolve("artifacts").toString(), "--run-id", id, "--mode", run.path("mode").asText(), "--asset", run.path("asset").asText()));
                if (input != null) args.addAll(List.of("--file", input.toString()));
                if (limit != null) args.addAll(List.of("--limit", limit.toString()));
                if (run.has("selectedRows")) args.addAll(List.of("--listing-rows-file", runtime.resolve(id).resolve("listing_rows.json").toString()));
                if (balanced) args.add("--balanced");
                if (run.path("replaySelection").asBoolean()) args.addAll(List.of("--selection-file", runtime.resolve(id).resolve("selection.json").toString()));
                if (run.has("inheritedIgnoreCount")) args.addAll(List.of("--accepted-findings-file", runtime.resolve(id).resolve("review/inherited-ignores.json").toString()));
                if (resumeFrom != null) args.addAll(List.of("--resume-from", resumeFrom));
                if (resumeFrom == null && input != null && Set.of("check", "input").contains(run.path("mode").asText())
                        && !run.path("startedBy").asText().isBlank()) {
                    try { args.addAll(List.of("--sot-reuse-candidates", writeSotReuseCandidates(run).toString())); }
                    catch (IOException unavailable) { log(run, "SOT reuse is unavailable; starting fresh validation."); }
                }
                process = bridgeProcess(args).start();
                persistQuietly(run);
            }
            Process running;
            synchronized (this) { running = process; }
            deadline = timer.schedule(() -> failAndStop(id, "Execution exceeded the configured time limit."), timeout, TimeUnit.SECONDS);
            try (BufferedReader reader = new BufferedReader(new InputStreamReader(running.getInputStream(), StandardCharsets.UTF_8))) {
                String line;
                while ((line = reader.readLine()) != null) accept(id, line);
            }
            int exit = running.waitFor();
            synchronized (this) {
                if (closing) return;
                ObjectNode run = requireRun(id);
                if (!TERMINAL.contains(run.path("status").asText()) && !recoverCompletedLoad(run, runtime.resolve(id))) fail(run, "The QA process ended without a result (exit " + exit + "). Check the execution log.");
                else if (exit != 0 && !run.path("status").asText().equals("CANCELLED")) fail(run, run.path("error").asText("The QA process failed."));
                notePendingLoad(run);
                persistQuietly(run);
            }
        } catch (Exception ex) {
            synchronized (this) { if (closing) return; ObjectNode run = requireRun(id); if (!run.path("status").asText().equals("CANCELLED")) { fail(run, "Unable to execute QA: " + ex.getMessage()); persistQuietly(run); } }
        } finally {
            if (deadline != null) deadline.cancel(false);
            synchronized (this) { if (id.equals(activeId)) { activeId = null; process = null; } }
        }
    }

    /** Every bridge process, runs and the database status check alike, gets the same working directory and environment. */
    private ProcessBuilder bridgeProcess(List<String> args) {
        ProcessBuilder builder = new ProcessBuilder(args).directory(project.toFile()).redirectErrorStream(true);
        builder.environment().put("PYTHONIOENCODING", "utf-8");
        builder.environment().put("BARKR_ENV_OVERRIDE", "1");
        return builder;
    }

    static final Set<String> DATABASE_FAILURE_REASONS = Set.of("refused", "timeout", "authentication", "missing_database", "unavailable");
    private static final org.slf4j.Logger LOG = org.slf4j.LoggerFactory.getLogger(QaService.class);
    private final Object databaseStatusLock = new Object();
    private ObjectNode databaseStatus;
    private long databaseStatusAt;
    private Duration databaseReachableTtl = Duration.ofSeconds(15), databaseFailureTtl = Duration.ofSeconds(5), databaseCheckTimeout = Duration.ofSeconds(20);

    /** Tests shorten the cache and the check timeout. */
    void setDatabaseStatusTimings(Duration reachableTtl, Duration failureTtl, Duration checkTimeout) {
        synchronized (databaseStatusLock) { databaseReachableTtl = reachableTtl; databaseFailureTtl = failureTtl; databaseCheckTimeout = checkTimeout; databaseStatus = null; }
    }

    /**
     * Whether the database that runs use is reachable, for the Run page. It runs the bridge's read-only SELECT 1 with the
     * run environment. One check at a time: concurrent callers wait for it and share its result, which is reused for 15 s
     * (5 s after a failure, so "Check again" soon sees a recovered database). Never returns the host, user or password.
     */
    public ObjectNode databaseStatus() {
        synchronized (databaseStatusLock) {
            Duration ttl = databaseStatus != null && databaseStatus.path("reachable").asBoolean() ? databaseReachableTtl : databaseFailureTtl;
            if (databaseStatus == null || System.nanoTime() - databaseStatusAt >= ttl.toNanos()) {
                databaseStatus = checkDatabaseStatus();
                databaseStatusAt = System.nanoTime();
            }
            return databaseStatus.deepCopy();
        }
    }

    private ObjectNode checkDatabaseStatus() {
        ObjectNode status = json.createObjectNode();
        Process check = null;
        try {
            check = bridgeProcess(List.of(python, "-u", bridge.toString(), "--project", project.toString(), "--check-database")).start();
            check.getOutputStream().close();
            InputStream output = check.getInputStream();
            CompletableFuture<String> text = CompletableFuture.supplyAsync(() -> readBounded(output, 65536));
            if (!check.waitFor(databaseCheckTimeout.toMillis(), TimeUnit.MILLISECONDS)) {
                check.descendants().forEach(ProcessHandle::destroyForcibly);
                check.destroyForcibly();
                return databaseFailure(status, "timeout", "The database check did not finish in time.");
            }
            List<String> lines = text.get(5, TimeUnit.SECONDS).lines().toList();
            for (int index = lines.size() - 1; index >= 0; index--) {
                String line = lines.get(index);
                JsonNode result;
                try { result = json.readTree(line); } catch (IOException notJson) { continue; }
                if (result == null || !result.isObject() || !result.path("reachable").isBoolean()) continue;
                if (result.path("reachable").asBoolean()) {
                    String name = result.path("database").asText("").strip();
                    if (name.isEmpty() || name.length() > 128) break;
                    return status.put("reachable", true).put("database", name).put("checkedAt", Instant.now().toString());
                }
                // The bridge maps each known reason to fixed text; anything else is reported generically.
                String reason = result.path("reason").asText("");
                String message = result.path("message").asText("").strip();
                if (!DATABASE_FAILURE_REASONS.contains(reason) || message.isEmpty() || message.length() > 300) break;
                return databaseFailure(status, reason, message);
            }
            LOG.warn("Database status check returned no result (exit {})", check.exitValue());
        } catch (Exception failure) {
            if (failure instanceof InterruptedException) Thread.currentThread().interrupt();
            if (check != null) { check.descendants().forEach(ProcessHandle::destroyForcibly); check.destroyForcibly(); }
            LOG.warn("Database status check could not run: {}", failure.getClass().getSimpleName());
        }
        return databaseFailure(status, "unavailable", "The database status check could not run on the server.");
    }

    private static ObjectNode databaseFailure(ObjectNode status, String reason, String message) {
        return status.put("reachable", false).put("reason", reason).put("message", message).put("checkedAt", Instant.now().toString());
    }

    /** Keeps the first bytes and drains the rest, so a noisy process can never block on a full pipe. */
    private static String readBounded(InputStream input, int limit) {
        ByteArrayOutputStream kept = new ByteArrayOutputStream();
        byte[] buffer = new byte[8192];
        try (input) {
            for (int read; (read = input.read(buffer)) != -1; ) kept.write(buffer, 0, Math.min(read, Math.max(0, limit - kept.size())));
        } catch (IOException closed) { /* The process ended or was stopped; use what was read. */ }
        return kept.toString(StandardCharsets.UTF_8);
    }

    Path writeSotReuseCandidates(ObjectNode run) throws IOException {
        String owner = run.path("startedBy").asText(), id = run.path("id").asText();
        var candidates = json.createObjectNode().put("owner", owner);
        ArrayNode ids = candidates.putArray("runs");
        runs.values().stream().filter(previous -> !previous.path("id").asText().equals(id)
                && previous.path("sotReusable").asBoolean(false)
                && Set.of("PASSED", "WARNING", "FAILED").contains(previous.path("status").asText())
                && owner.equals(previous.path("startedBy").asText())
                && run.path("fileSha256").asText().equals(previous.path("fileSha256").asText())
                && run.path("filename").asText().equals(previous.path("filename").asText())
                && run.path("mode").asText().equals(previous.path("mode").asText()))
            .sorted(Comparator.comparing((ObjectNode previous) -> previous.path("startedAt").asText()).reversed())
            .limit(20).forEach(previous -> ids.add(previous.path("id").asText()));
        Path directory = runtime.resolve(id), destination = directory.resolve("sot_reuse_candidates.json");
        Path temporary = Files.createTempFile(directory, ".sot-reuse-", ".tmp");
        try {
            json.writeValue(temporary.toFile(), candidates);
            Files.move(temporary, destination, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        } finally { Files.deleteIfExists(temporary); }
        return destination;
    }

    synchronized void accept(String id, String line) throws IOException {
        ObjectNode run = requireRun(id);
        if (TERMINAL.contains(run.path("status").asText())) return;
        String now = Instant.now().toString();
        run.put("lastEventAt", now);
        JsonNode event;
        try { event = json.readTree(line); } catch (Exception e) { log(run, line); return; }
        if (event == null || !event.isObject()) { log(run, line); return; }
        switch (event.path("type").asText()) {
            case "stage" -> {
                for (JsonNode s : run.withArray("stages")) if (s.path("id").asText().equals(event.path("name").asText())) {
                    ObjectNode stage = (ObjectNode) s;
                    run.put("lastProgressAt", now);
                    if (event.path("status").asText().equals("RUNNING")) {
                        if (!s.path("status").asText().equals("RUNNING")) stage.put("startedAt", now).remove("completedAt");
                        if (!run.path("progress").path("stage").asText().equals(s.path("id").asText()))
                            run.putObject("progress").put("stage", s.path("id").asText()).put("updatedAt", now);
                        run.put("lastProgressAt", now);
                    } else if (s.path("status").asText().equals("RUNNING")) stage.put("completedAt", now);
                    ((ObjectNode) s).put("status", event.path("status").asText()).put("message", event.path("message").asText());
                    log(run, s.path("label").asText() + ": " + event.path("status").asText() + " — " + event.path("message").asText());
                }
            }
            case "log" -> log(run, event.path("message").asText());
            case "database" -> run.put("databaseName", event.path("name").asText());
            case "assets" -> {
                // Records per asset type in the whole file; anything unexpected counts as unknown, so it can never look like one asset.
                ObjectNode assets = json.createObjectNode();
                for (var entry : event.path("counts").properties()) {
                    boolean known = SourceBucket.ASSET_FOLDERS.containsKey(entry.getKey());
                    String key = known ? entry.getKey() : "unknown";
                    assets.put(key, assets.path(key).asLong() + Math.max(known ? 0 : 1, entry.getValue().asLong()));
                }
                run.set("fileAssets", assets);
            }
            case "sot_cache" -> {
                if (event.path("ready").asBoolean(false) && Files.isRegularFile(runtime.resolve(id).resolve("artifacts/sot_reuse.json")))
                    run.put("sotReusable", true);
            }
            case "progress" -> {
                JsonNode processed = event.path("processed"), total = event.path("total");
                String stageId = event.path("stage").asText();
                boolean currentStage = false;
                for (JsonNode s : run.withArray("stages"))
                    if (s.path("id").asText().equals(stageId) && s.path("status").asText().equals("RUNNING")) currentStage = true;
                if (!currentStage || !processed.isIntegralNumber() || !processed.canConvertToLong() || processed.asLong() < 0
                        || (event.hasNonNull("total") && (!total.isIntegralNumber() || !total.canConvertToLong() || total.asLong() < processed.asLong()))) return;
                ObjectNode progress = run.path("progress").isObject() ? (ObjectNode) run.path("progress")
                        : run.putObject("progress").put("stage", stageId).put("updatedAt", now);
                if (progress.has("processed") && processed.asLong() < progress.path("processed").asLong()) return;
                if (!event.hasNonNull("total") && progress.has("total") && processed.asLong() > progress.path("total").asLong()) return;
                boolean advanced = !progress.has("processed") || processed.asLong() > progress.path("processed").asLong()
                        || (event.hasNonNull("total") && !progress.has("total"));
                progress.put("processed", processed.asLong()).put("unit", "records");
                if (event.hasNonNull("total")) progress.put("total", total.asLong());
                if (advanced) { progress.put("updatedAt", now); run.put("lastProgressAt", now); }
            }
            case "counts" -> {
                for (String key : List.of("records", "loaded", "skipped", "failed", "processed", "not_processed")) {
                    if (event.has(key)) ((ObjectNode) run.path("counts")).put(key, event.path(key).asInt());
                }
                run.put("listingCountKnown", true);
            }
            case "error" -> {
                persistAppliedIgnores(id);
                fail(run, event.path("message").asText("QA execution failed."));
            }
            case "result" -> {
                String status = event.path("status").asText();
                if (!Set.of("PASSED", "FAILED", "WARNING").contains(status)) throw new IOException("Invalid result from QA adapter");
                persistAppliedIgnores(id);
                run.put("status", status).put("completedAt", Instant.now().toString());
                if (event.hasNonNull("error")) run.put("error", event.path("error").asText());
                run.set("counts", event.path("counts"));
                run.put("listingCountKnown", true);
                log(run, "QA completed: " + status);
            }
            default -> log(run, line);
        }
        refreshDatabaseLabel(run);
        persistQuietly(run);
    }

    private void persistAppliedIgnores(String id) throws IOException {
        if (!requireRun(id).has("inheritedIgnoreCount")) return;
        Path applied = runtime.resolve(id).resolve("artifacts/applied_ignores.json");
        if (!Files.isRegularFile(applied)) return;
        JsonNode entries = json.readTree(applied.toFile());
        if (!entries.isArray()) throw new IOException("Invalid inherited review decisions.");
        Path source = runtime.resolve(id).resolve("artifacts/sot_report_original_issues.json");
        String version = new NativeQaReport(json).version(source);
        Map<String, List<String>> columns = new LinkedHashMap<>();
        for (JsonNode entry : entries) {
            if (!entry.path("problematic_key").isTextual() || !entry.path("issue").isTextual()) throw new IOException("Invalid inherited review decision.");
            columns.computeIfAbsent(entry.path("problematic_key").asText(), unused -> new ArrayList<>()).add(entry.path("issue").asText());
        }
        for (var column : columns.entrySet()) issueIgnores.setColumn(id, version, column.getKey(), column.getValue(), true);
    }

    private void log(ObjectNode run, String message) {
        message = message.replaceAll("(?i)(password[=:\\s]+)[^\\s,;]+", "$1[redacted]");
        ArrayNode logs = run.withArray("logs");
        if (logs.size() >= 1200) logs.remove(0);
        logs.addObject().put("at", Instant.now().toString()).put("message", message.substring(0, Math.min(4000, message.length())));
    }

    private void fail(ObjectNode run, String message) {
        run.put("status", "FAILED").put("error", message).put("completedAt", Instant.now().toString());
        log(run, message);
        finishStages(run, "FAILED");
        refreshDatabaseLabel(run);
    }

    private static void finishStages(ObjectNode run, String status) {
        boolean marked = false;
        for (JsonNode s : run.withArray("stages")) {
            String previous = s.path("status").asText();
            if (previous.equals("RUNNING")) { ((ObjectNode) s).put("status", status); marked = true; }
            else if (previous.equals("PENDING")) {
                ((ObjectNode) s).put("status", !marked && status.equals("FAILED") ? "FAILED" : "SKIPPED");
                marked = true;
            }
        }
    }

    private synchronized void failAndStop(String id, String reason) {
        ObjectNode run = requireRun(id);
        if (TERMINAL.contains(run.path("status").asText())) return;
        fail(run, reason);
        persistQuietly(run);
        stopProcess();
    }

    public synchronized ObjectNode cancel(String id) {
        ObjectNode run = requireRun(id);
        ActivityLog.run(run);
        if (TERMINAL.contains(run.path("status").asText())) throw error(HttpStatus.CONFLICT, "This run has already finished.");
        run.put("status", "CANCELLED").put("completedAt", Instant.now().toString());
        finishStages(run, "CANCELLED");
        refreshDatabaseLabel(run);
        log(run, "Execution cancelled by user.");
        if (id.equals(activeId)) stopProcess();
        persistQuietly(run);
        return run.deepCopy();
    }

    private void stopProcess() {
        if (process != null) { process.descendants().forEach(ProcessHandle::destroyForcibly); process.destroyForcibly(); }
    }

    private void persist(ObjectNode run) throws IOException {
        Path dir = runtime.resolve(run.path("id").asText());
        ObjectNode snapshot = run.deepCopy();
        snapshot.remove("stateSaveWarning");
        if (stateStore.write(dir, snapshot)) run.remove("stateSaveWarning");
        else run.put("stateSaveWarning", "The run status file is locked. Progress is saved in a recovery snapshot; loading and report generation can continue.");
    }

    private void persistQuietly(ObjectNode run) {
        try { persist(run); } catch (IOException e) {
            run.put("stateSaveWarning", "The portal could not save the latest run status. Check available disk space and access to the runtime folder.");
            System.err.println("Could not persist QA run (" + e.getClass().getSimpleName() + "): " + e.getMessage());
        }
    }

    private boolean recoverCompletedLoad(ObjectNode run, Path dir) {
        String status = run.path("status").asText();
        String previousError = run.path("error").asText();
        boolean interruptedSave = status.equals("FAILED") && (previousError.contains("run.json")
                || previousError.startsWith("The portal stopped before this execution completed."));
        if (!run.path("mode").asText().equals("load") || (TERMINAL.contains(status) && !interruptedSave)) return false;
        Path artifacts = dir.resolve("artifacts");
        for (String name : List.of("evidence.json", "load_results.csv", "run_summary.csv", "detailed_report.csv")) {
            Path file = artifacts.resolve(name);
            if (!Files.isRegularFile(file) || Files.isSymbolicLink(file)) return false;
        }
        try {
            JsonNode evidence = json.readTree(artifacts.resolve("evidence.json").toFile());
            JsonNode summary = evidence.path("summary");
            String outcome = summary.path("status").asText();
            if (!evidence.path("mode").asText().equals("load") || !summary.path("run_id").asText().equals(run.path("id").asText())
                    || !Set.of("PASSED", "FAILED").contains(outcome)) return false;
            int loaded = 0, skipped = 0, failed = 0;
            if (!evidence.path("rows").isArray()) return false;
            for (JsonNode row : evidence.path("rows")) {
                switch (row.path("action").asText()) {
                    case "loaded" -> loaded++;
                    case "skipped" -> skipped++;
                    case "failed" -> failed++;
                    default -> { return false; }
                }
            }
            int records = summary.path("records").asInt(-1), unprocessed = summary.path("not_processed").asInt(-1);
            if (unprocessed < 0 || records != loaded + skipped + failed + unprocessed || summary.path("loaded").asInt(-1) != loaded
                    || summary.path("skipped").asInt(-1) != skipped || summary.path("failed").asInt(-1) != failed
                    || summary.path("processed").asInt(-1) != loaded + skipped + failed
                    || (outcome.equals("PASSED") && (failed > 0 || unprocessed > 0))) return false;
            // Only recover after the final CSV was completed, with matching outcome and counts.
            try (Reader reader = Files.newBufferedReader(artifacts.resolve("run_summary.csv"), StandardCharsets.UTF_8);
                 CSVParser parser = CSVFormat.DEFAULT.builder().setHeader().setSkipHeaderRecord(true).get().parse(reader)) {
                Iterator<CSVRecord> rows = parser.iterator();
                if (!rows.hasNext()) return false;
                CSVRecord csv = rows.next();
                if (!csv.get("run_id").equals(run.path("id").asText()) || !csv.get("status").equals(outcome)
                        || Integer.parseInt(csv.get("records")) != records || Integer.parseInt(csv.get("skipped")) != skipped
                        || Integer.parseInt(csv.get("loaded")) != loaded || Integer.parseInt(csv.get("failed")) != failed) return false;
            }
            String completedAt = Instant.parse(summary.path("end_time").asText()).toString();
            ObjectNode counts = json.createObjectNode();
            for (String key : List.of("records", "checks", "passed", "failed", "warnings", "loaded", "skipped", "processed", "not_processed")) counts.put(key, summary.path(key).asInt());
            run.set("counts", counts);
            run.put("status", outcome).put("completedAt", completedAt).put("listingCountKnown", true).put("recoveredFromReports", true);
            run.remove("error");
            if (summary.hasNonNull("error_reason")) run.put("error", summary.path("error_reason").asText());
            for (JsonNode node : run.withArray("stages")) {
                ObjectNode stage = (ObjectNode) node;
                switch (stage.path("id").asText()) {
                    case "validation" -> stage.put("status", "PASSED").put("message", records + " records selected for loading");
                    case "push" -> stage.put("status", summary.path("push_status").asText(outcome)).put("message", loaded + " loaded; " + skipped + " duplicate IDs skipped; " + failed + " failed; " + unprocessed + " not processed");
                    case "reports" -> stage.put("status", "PASSED").put("message", "Loading report ready");
                }
            }
            log(run, "Recovered the completed loading result and counts from existing reports after a status-save interruption. No database load was repeated.");
            return true;
        } catch (IOException | RuntimeException invalidEvidence) { return false; }
    }

    public synchronized List<ObjectNode> reports() throws IOException {
        List<ObjectNode> result = new ArrayList<>();
        for (ObjectNode run : runs.values()) {
            if (!RunVisibility.canView(run)) continue;
            Path artifacts = runtime.resolve(run.path("id").asText()).resolve("artifacts");
            if (!Files.isDirectory(artifacts)) continue;
            Path nativeJson = artifacts.resolve("sot_report_original_issues.json");
            boolean nativeAvailable = TERMINAL.contains(run.path("status").asText()) && Files.isRegularFile(nativeJson) && !Files.isSymbolicLink(nativeJson);
            if (nativeAvailable) {
                Path presentation = new NativeQaReport(json).spreadsheetCsv(nativeJson, artifacts.getParent().resolve("portal_reports"));
                ObjectNode item = report(presentation, run.path("id").asText(), run.path("filename").asText(), "QA JSON report",
                        run.path("status").asText(), run.path("asset").asText(), false);
                item.put("name", reportFilename(run, "sot_report.csv"));
                reportNames.put(item.path("id").asText(), item.path("name").asText());
                nativeReportSources.put(item.path("id").asText(), nativeJson);
                reportJsonSources.put(item.path("id").asText(), nativeJson);
                item.put("hasJson", true);
                result.add(item);
                // SOT review decisions apply only to SOT. Later failures must remain accessible.
                for (String name : List.of("database_qa.csv", "qa_findings.csv", "execution_failure.csv")) {
                    Path stageReport = artifacts.resolve(name);
                    if (Files.isRegularFile(stageReport) && !Files.isSymbolicLink(stageReport)) {
                        result.add(report(stageReport, run.path("id").asText(), run.path("filename").asText(),
                                stageReportType(name), run.path("status").asText(), run.path("asset").asText(), false));
                    }
                }
            }
            try (Stream<Path> files = Files.list(artifacts)) {
                for (Path path : files.filter(p -> Files.isRegularFile(p) && !Files.isSymbolicLink(p)
                        && Set.of("run_summary.csv", "detailed_report.csv").contains(p.getFileName().toString())).toList()) {
                    if (nativeAvailable && path.getFileName().toString().equals("detailed_report.csv")) continue;
                    String type = path.getFileName().toString().equals("run_summary.csv") ? "Run summary" : run.path("mode").asText().equals("load") ? "Loading results" : "Detailed findings";
                    result.add(report(path, run.path("id").asText(), run.path("filename").asText(), type, run.path("status").asText(), run.path("asset").asText(), false));
                }
            }
        }
        Path old = project.resolve("reports");
        if (RunVisibility.canViewUnowned() && Files.isDirectory(old)) try (Stream<Path> files = Files.walk(old, 12)) {
            for (Path path : files.filter(p -> Files.isRegularFile(p) && !Files.isSymbolicLink(p) && p.toString().toLowerCase().endsWith(".csv")).toList()) {
                if (path.toRealPath().startsWith(old.toRealPath())) result.add(report(path, "", "Existing engine report", "Database QA", "ARCHIVED", "all", true));
            }
        }
        result.sort(Comparator.comparing((ObjectNode r) -> r.path("createdAt").asText()).reversed());
        return result;
    }

    private static String stageReportType(String name) {
        return switch (name) {
            case "database_qa.csv" -> "Database QA results";
            case "qa_findings.csv" -> "JSON QA results";
            case "execution_failure.csv" -> "Execution failure";
            default -> "";
        };
    }

    private ObjectNode report(Path path, String runId, String source, String type, String status, String asset, boolean legacy) throws IOException {
        String id = digest(path.toAbsolutePath().normalize().toString());
        reportPaths.put(id, path);
        reportRuns.put(id, runId);
        String name = legacy ? path.getFileName().toString() : reportFilename(requireRun(runId), path.getFileName().toString());
        reportNames.put(id, name);
        Path evidence = path.resolveSibling("evidence.json");
        boolean hasJson = Set.of("detailed_report.csv", "database_qa.csv", "qa_findings.csv").contains(path.getFileName().toString()) && Files.isRegularFile(evidence) && !Files.isSymbolicLink(evidence);
        if (hasJson) reportJsonSources.put(id, evidence);
        ObjectNode item = json.createObjectNode().put("id", id).put("name", name).put("runId", runId).put("source", source).put("type", type)
                .put("status", status).put("asset", asset).put("bytes", Files.size(path)).put("createdAt", Files.getLastModifiedTime(path).toInstant().toString()).put("legacy", legacy).put("hasJson", hasJson);
        if (!legacy && requireRun(runId).hasNonNull("startedBy")) item.put("startedBy", requireRun(runId).path("startedBy").asText());
        return item;
    }

    public Path reportPath(String id) throws IOException {
        Path path = reportReferencePath(id);
        Path source = nativeReportSources.get(id);
        return source == null ? path : new NativeQaReport(json).spreadsheetCsv(source, source.getParent().getParent().resolve("portal_reports"), ignoredIssues(source.getParent().getParent().getFileName().toString()).ignored());
    }
    private Path reportReferencePath(String id) throws IOException {
        if (!reportPaths.containsKey(id)) reports();
        Path path = reportPaths.get(id);
        if (path == null) throw error(HttpStatus.NOT_FOUND, "Report not found.");
        // Report IDs are cached across sessions: authorize every use, including cached downloads.
        String runId = reportRuns.get(id);
        if (runId == null || (runId.isEmpty() && !RunVisibility.canViewUnowned())) throw error(HttpStatus.NOT_FOUND, "Report not found.");
        if (!runId.isEmpty()) requireRun(runId);
        return path;
    }

    public ObjectNode preview(String id) throws IOException {
        return preview(id, 0);
    }

    public ObjectNode preview(String id, int page) throws IOException {
        return preview(id, page, false);
    }
    public ObjectNode preview(String id, int page, boolean showIgnored) throws IOException {
        Path path = reportReferencePath(id);
        Path nativeSource = nativeReportSources.get(id);
        if (nativeSource != null) {
            try { return new NativeQaReport(json).preview(nativeSource, page, ignoredIssues(nativeSource.getParent().getParent().getFileName().toString()).ignored(), showIgnored); }
            catch (IllegalArgumentException ex) { throw error(HttpStatus.BAD_REQUEST, ex.getMessage()); }
        }
        ObjectNode result = json.createObjectNode();
        String requestedName = path.getFileName().toString();
        if (!stageReportType(requestedName).isEmpty()) {
            ObjectNode stage = stageReportPreview(path);
            String runId = reportRuns.get(id);
            // The JSON QA CSV lists only the checks that did not pass, so a clean file gives an empty report:
            // the run's counts say how many checks ran, so the page can tell a clean result from a missing one.
            if (requestedName.equals("qa_findings.csv") && runId != null && !runId.isEmpty()) {
                JsonNode counts = requireRun(runId).path("counts");
                stage.put("onlyFindings", true).put("checks", counts.path("checks").asLong()).put("records", counts.path("records").asLong());
            }
            return stage;
        }
        if (requestedName.equals("run_summary.csv")) result.put("kind", "pipeline_summary");
        if (requestedName.equals("detailed_report.csv")) result.put("kind", "detailed_report");
        Path failureSummary = path.resolveSibling("sot_failure_summary.csv");
        if (requestedName.equals("sot_findings.csv") && Files.isRegularFile(failureSummary) && !Files.isSymbolicLink(failureSummary)) {
            path = failureSummary;
            result.put("kind", "sot_summary").put("downloadIncludesAllFindings", true);
        } else if (requestedName.equals("sot_failure_summary.csv")) {
            result.put("kind", "sot_summary").put("downloadIncludesAllFindings", false);
        } else if (requestedName.equals("sot_warnings.csv")) {
            Path warningSummary = path.resolveSibling("sot_warning_summary.csv");
            if (Files.isRegularFile(warningSummary) && !Files.isSymbolicLink(warningSummary)) {
                path = warningSummary;
                result.put("kind", "sot_warning_summary").put("downloadIncludesAllFindings", true);
            }
        } else if (requestedName.equals("sot_warning_summary.csv")) {
            result.put("kind", "sot_warning_summary").put("downloadIncludesAllFindings", false);
        }
        ArrayNode columns = result.putArray("columns");
        ArrayNode rows = result.putArray("rows");
        try (Reader reader = Files.newBufferedReader(path, StandardCharsets.UTF_8);
             CSVParser parser = CSVFormat.DEFAULT.builder().setHeader().setSkipHeaderRecord(true).setMaxRows(101).get().parse(reader)) {
            List<String> headers = parser.getHeaderNames();
            headers.stream().limit(100).forEach(h -> columns.add(h.replace("\uFEFF", "")));
            int count = 0;
            for (CSVRecord record : parser) {
                if (count++ == 100) { result.put("truncated", true); break; }
                ArrayNode row = rows.addArray();
                for (int i = 0; i < Math.min(headers.size(), 100); i++) {
                    String value = i < record.size() ? record.get(i) : "";
                    row.add(value.length() > 2000 ? value.substring(0, 2000) + "…" : value);
                }
            }
        }
        return result;
    }

    private ObjectNode stageReportPreview(Path path) throws IOException {
        ObjectNode result = json.createObjectNode().put("kind", "stage_findings")
                .put("title", stageReportType(path.getFileName().toString()));
        ArrayNode columns = result.putArray("columns"), rows = result.putArray("rows");
        List<ArrayNode> failures = new ArrayList<>(), passed = new ArrayList<>();
        int total = 0, findings = 0;
        try (Reader reader = Files.newBufferedReader(path, StandardCharsets.UTF_8);
             CSVParser parser = CSVFormat.DEFAULT.builder().setHeader().setSkipHeaderRecord(true).get().parse(reader)) {
            List<String> sourceHeaders = parser.getHeaderNames();
            List<String> headers = new ArrayList<>(sourceHeaders);
            if (headers.remove("status")) headers.add(0, "status");
            headers.stream().limit(100).forEach(h -> columns.add(h.replace("\uFEFF", "")));
            for (CSVRecord record : parser) {
                total++;
                boolean failure = !record.isMapped("status") || !record.get("status").equalsIgnoreCase("PASS");
                if (failure) findings++;
                List<ArrayNode> destination = failure ? failures : passed;
                if (destination.size() >= 100) continue;
                ArrayNode row = json.createArrayNode();
                for (int i = 0; i < Math.min(headers.size(), 100); i++) {
                    int sourceIndex = sourceHeaders.indexOf(headers.get(i));
                    String value = sourceIndex < record.size() ? record.get(sourceIndex) : "";
                    row.add(value.length() > 2000 ? value.substring(0, 2000) + "…" : value);
                }
                destination.add(row);
            }
        }
        for (ArrayNode row : failures) rows.add(row);
        for (ArrayNode row : passed) { if (rows.size() == 100) break; rows.add(row); }
        return result.put("totalRows", total).put("findings", findings).put("truncated", total > rows.size());
    }

    public ObjectNode affectedIds(String id, int row, int page) throws IOException {
        return affectedIds(id, row, page, "");
    }

    public ObjectNode affectedIds(String id, int row, int page, String search) throws IOException {
        reportReferencePath(id);
        Path source = nativeReportSources.get(id);
        if (source == null) throw error(HttpStatus.BAD_REQUEST, "This report has no native affected_ids column.");
        try { return new NativeQaReport(json).affectedIds(source, row, page, search); }
        catch (IllegalArgumentException ex) { throw error(HttpStatus.BAD_REQUEST, ex.getMessage()); }
    }

    public Path spreadsheetReportPath(String id) throws IOException {
        reportReferencePath(id);
        Path source = nativeReportSources.get(id);
        if (source == null) throw error(HttpStatus.BAD_REQUEST, "Spreadsheet ID export requires a native QA JSON report.");
        return new NativeQaReport(json).spreadsheetCsv(source, source.getParent().getParent().resolve("portal_reports"), ignoredIssues(source.getParent().getParent().getFileName().toString()).ignored());
    }

    public String reportName(String id) throws IOException { reportReferencePath(id); return reportNames.get(id); }

    public Path jsonReportPath(String id) throws IOException {
        reportReferencePath(id);
        Path source = reportJsonSources.get(id);
        if (source == null) throw error(HttpStatus.NOT_FOUND, "An original JSON download is available only for detailed reports with retained JSON evidence.");
        Path nativeSource = nativeReportSources.get(id);
        return nativeSource == null ? source : new NativeQaReport(json).filteredJson(nativeSource, ignoredIssues(nativeSource.getParent().getParent().getFileName().toString()).ignored());
    }

    public ObjectNode ignoreFinding(String reportId, int row, JsonNode request) throws IOException {
        reportReferencePath(reportId); Path source = nativeReportSources.get(reportId);
        if (source == null) throw error(HttpStatus.BAD_REQUEST, "Only findings in a run's QA report can be ignored.");
        String runId = source.getParent().getParent().getFileName().toString();
        if (!TERMINAL.contains(getRun(runId).path("status").asText())) throw error(HttpStatus.CONFLICT, "Wait for this QA run to finish.");
        if (!request.path("ignored").isBoolean() || !request.path("sourceVersion").isTextual()) throw error(HttpStatus.BAD_REQUEST, "Provide the report version and ignore decision.");
        NativeQaReport nativeReport = new NativeQaReport(json);
        NativeQaReport.Finding finding;
        List<String> issues;
        try {
            finding = nativeReport.finding(source, row, request.path("sourceVersion").asText());
            issues = nativeReport.columnIssues(source, finding.problematicKey(), request.path("sourceVersion").asText());
        }
        catch (IllegalArgumentException ex) { throw error(HttpStatus.CONFLICT, ex.getMessage()); }
        ActivityLog.run(getRun(runId));
        ActivityLog.action(request.path("ignored").asBoolean() ? "FINDINGS_IGNORED" : "FINDINGS_RESTORED");
        ActivityLog.detail("reportId", reportId);
        ActivityLog.detail("column", finding.problematicKey());
        issueIgnores.setColumn(runId, request.path("sourceVersion").asText(), finding.problematicKey(), issues, request.path("ignored").asBoolean());
        return preview(reportId, Math.max(0, request.path("page").asInt()), request.path("showIgnored").asBoolean());
    }

    public synchronized ObjectNode configuration() throws IOException {
        ObjectNode result = json.createObjectNode();
        result.put("readOnly", true).put("managed", managedConfig).put("maxUploadMB", maxUploadMb)
                .put("databaseCredentials", managedConfig ? "Managed by the deployment; never sent to the browser" : "Configured in the workspace-root .env; never sent to the browser");
        Path rules = project.resolve("config/qa_rules.json");
        result.set("rules", Files.isRegularFile(rules) ? json.readTree(rules.toFile()) : json.createObjectNode());
        ArrayNode mappings = result.putArray("mappings");
        Path mappingDir = project.resolve("config/sot_feature_rules");
        if (Files.isDirectory(mappingDir)) try (Stream<Path> files = Files.list(mappingDir)) {
            for (Path path : files.filter(p -> p.toString().endsWith(".json") && Files.isRegularFile(p, LinkOption.NOFOLLOW_LINKS)).sorted().toList())
                mappings.addObject().put("name", path.getFileName().toString()).put("bytes", Files.size(path)).put("sha256", fileDigest(path));
        }
        return result;
    }

    private static String digest(String value) {
        try { return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8))).substring(0, 24); }
        catch (Exception e) { throw new IllegalStateException(e); }
    }

    private static String fileDigest(Path path) throws IOException {
        try {
            MessageDigest hash = MessageDigest.getInstance("SHA-256");
            try (InputStream in = Files.newInputStream(path)) { byte[] buffer = new byte[65536]; int read; while ((read = in.read(buffer)) > 0) hash.update(buffer, 0, read); }
            return HexFormat.of().formatHex(hash.digest());
        } catch (java.security.NoSuchAlgorithmException e) { throw new IllegalStateException(e); }
    }

    /** Stops the bridge and waits for the run's worker, so nothing writes to runtime/ after the service is gone.
     *  The worker records nothing about a run the shutdown interrupted: the next start marks it as stopped by the
     *  portal, or recovers a load that completed, exactly as after a crash. The lock is released before waiting,
     *  because the worker needs it to finish. */
    @PreDestroy public void close() {
        synchronized (this) { closing = true; stopProcess(); }
        executor.shutdownNow(); timer.shutdownNow();
        try {
            if (!executor.awaitTermination(15, TimeUnit.SECONDS)) LOG.warn("The run worker did not stop within 15 seconds of shutdown.");
        } catch (InterruptedException interrupted) { Thread.currentThread().interrupt(); }
    }
}

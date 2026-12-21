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
    private final Path project, runtime, bridge;
    private final String python;
    private final long timeout;
    private final long maxUploadMb;
    private final ObjectMapper json;
    private final ListingPreview listings;
    private final RunStateStore stateStore;
    private final IssueIgnoreStore issueIgnores;
    private final Map<String, ObjectNode> runs = new LinkedHashMap<>();
    private final Map<String, Path> reportPaths = new ConcurrentHashMap<>();
    private final Map<String, Path> nativeReportSources = new ConcurrentHashMap<>();
    private final Map<String, Path> reportJsonSources = new ConcurrentHashMap<>();
    private final Map<String, String> reportNames = new ConcurrentHashMap<>();
    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final ScheduledExecutorService timer = Executors.newSingleThreadScheduledExecutor();
    private Process process;
    private String activeId;
    /** Hosted mode: the deployment owns the database connection and mapping files, so the portal shows them read-only. */
    private volatile boolean managedConfig;

    public QaService(ObjectMapper json, @Value("${portal.project-dir}") String project,
            @Value("${portal.runtime-dir}") String runtime, @Value("${portal.bridge}") String bridge,
            @Value("${portal.python}") String python, @Value("${portal.timeout-seconds}") long timeout,
            @Value("${portal.max-upload-mb:1024}") long maxUploadMb) throws IOException {
        this.json = json;
        this.stateStore = new RunStateStore(json);
        this.project = Path.of(project).toAbsolutePath().normalize();
        this.runtime = Path.of(runtime).toAbsolutePath().normalize();
        this.issueIgnores = new IssueIgnoreStore(json, this.runtime);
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
    boolean managedConfig() { return managedConfig; }

    public synchronized ObjectNode health() {
        // runActive is what the deploy script waits on, so a release never interrupts a database load.
        return json.createObjectNode().put("status", "UP").put("engineAvailable", Files.isRegularFile(project.resolve("main.py")))
                .put("bridgeAvailable", Files.isRegularFile(bridge)).put("maxUploadMB", maxUploadMb).put("activeRun", activeId)
                .put("runActive", activeId != null).put("access", "Local workspace");
    }

    public synchronized List<ObjectNode> listRuns() {
        return runs.values().stream().sorted(Comparator.comparing((ObjectNode r) -> r.path("startedAt").asText()).reversed())
                .map(r -> { ObjectNode copy = runDetails(r.path("id").asText()); copy.remove("logs"); return copy; }).toList();
    }

    public synchronized ObjectNode getRun(String id) { return requireRun(id).deepCopy(); }

    /** Failed and cancelled runs say whether, and where, they can resume. */
    public synchronized ObjectNode runDetails(String id) {
        ObjectNode run = getRun(id);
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
        if (!Set.of("PASSED", "WARNING").contains(stages.getOrDefault("sot", ""))) return ResumePoint.unavailable("SOT validation did not finish in this run, so there is nothing to keep. Rerun it from the start.");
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
    @org.springframework.security.access.prepost.PreAuthorize("@pipelineAccess.mayRun(@qaService.getRun(#id).path('mode').asText(), authentication)")
    public synchronized ObjectNode resume(String id) throws IOException {
        ObjectNode run = requireRun(id);
        if (!TERMINAL.contains(run.path("status").asText())) throw error(HttpStatus.CONFLICT, "This run is still active.");
        ResumePoint point = resumePoint(run);
        if (point.stage() == null) throw error(HttpStatus.CONFLICT, point.reason());
        if (activeId != null) throw error(HttpStatus.CONFLICT, "Another QA run is active. Wait for it to finish or cancel it.");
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
            if (reached || stage.path("id").asText().equals("validation")) { stage.put("status", "PENDING"); stage.remove("message"); }
        }
        resumed.remove(List.of("error", "completedAt", "recoveredFromReports"));
        resumed.put("status", "QUEUED").put("resumedAt", now).put("listingCountKnown", false);
        resumed.set("counts", json.createObjectNode().put("records", 0).put("checks", 0).put("passed", 0).put("failed", 0).put("warnings", 0));
        log(resumed, "Resuming from " + label + " after the earlier attempt " + (run.path("status").asText().equals("CANCELLED") ? "was cancelled" : "stopped")
                + ". SOT validation is reused only if the source file, SOT rules and checker are unchanged" + (point.stage().equals("push") ? "; records that are already loaded are skipped." : "."));
        persist(resumed); // If the new state cannot be saved, the stopped run stays as it was.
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

    @org.springframework.security.access.prepost.PreAuthorize("@pipelineAccess.mayRun(@qaService.getRun(#id).path('mode').asText(), authentication)")
    public synchronized ObjectNode replay(String id, Path correctedInput, int revision) throws IOException {
        ObjectNode parent = requireRun(id);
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

    private ObjectNode requireRun(String id) {
        ObjectNode run = runs.get(id);
        if (run == null) throw error(HttpStatus.NOT_FOUND, "Run not found.");
        return run;
    }

    private static ResponseStatusException error(HttpStatus status, String message) { return new ResponseStatusException(status, message); }

    private Map<String, Path> sourcePaths(String mode) throws IOException {
        Path dir = project.resolve(mode.equals("check") ? "check" : "input");
        Map<String, Path> files = new LinkedHashMap<>();
        if (Files.isDirectory(dir)) try (Stream<Path> stream = Files.list(dir)) {
            for (Path path : stream.filter(p -> Files.isRegularFile(p) && !Files.isSymbolicLink(p) && p.toString().toLowerCase().endsWith(".json")).sorted().toList()) {
                if (path.toRealPath().startsWith(project.toRealPath())) files.put(digest(path.toString()), path);
            }
        }
        return files;
    }

    public List<ObjectNode> sources(String mode) throws IOException {
        if (!Set.of("load", "input", "check").contains(mode)) throw error(HttpStatus.BAD_REQUEST, "Unknown source mode.");
        List<ObjectNode> result = new ArrayList<>();
        for (var entry : sourcePaths(mode).entrySet()) result.add(json.createObjectNode().put("id", entry.getKey())
                .put("name", entry.getValue().getFileName().toString()).put("bytes", Files.size(entry.getValue())));
        return result;
    }

    public ObjectNode previewListings(String mode, String sourceId, MultipartFile file) throws IOException {
        if (!Set.of("load", "input", "check").contains(mode)) throw error(HttpStatus.BAD_REQUEST, "Choose a JSON loading mode.");
        boolean uploaded = file != null && !file.isEmpty();
        if (uploaded && sourceId != null && !sourceId.isBlank()) throw error(HttpStatus.BAD_REQUEST, "Choose an uploaded file or an existing file.");
        Path source = uploaded ? null : sourcePaths(mode).get(sourceId);
        if (!uploaded && source == null) throw error(HttpStatus.BAD_REQUEST, "Select or upload a JSON file.");
        String name = safeName(uploaded ? file.getOriginalFilename() : source.getFileName().toString());
        validateFileSize(uploaded ? file.getSize() : Files.size(source));
        try (InputStream input = uploaded ? file.getInputStream() : Files.newInputStream(source)) {
            ObjectNode metadata = listings.stage(name, input);
            return listings.page(metadata.path("previewId").asText(), "all", "", 1);
        }
    }

    public ObjectNode listingPage(String previewId, String asset, String search, int page) throws IOException { return listings.page(previewId, asset, search, page); }
    public void removeListingPreview(String previewId) throws IOException { listings.remove(previewId); }

    @org.springframework.security.access.prepost.PreAuthorize("@pipelineAccess.mayRun(#mode, authentication)")
    public synchronized ObjectNode create(String mode, String asset, String sourceId, MultipartFile file, Integer limit, boolean balanced) throws IOException {
        return create(mode, asset, sourceId, file, limit, balanced, null, null);
    }

    @org.springframework.security.access.prepost.PreAuthorize("@pipelineAccess.mayRun(#mode, authentication)")
    public synchronized ObjectNode create(String mode, String asset, String sourceId, MultipartFile file, Integer limit, boolean balanced, String previewId, String selectedRows) throws IOException {
        if (!Set.of("load", "input", "check", "database").contains(mode) || !ASSETS.contains(asset)) throw error(HttpStatus.BAD_REQUEST, "Choose a valid pipeline mode and asset type.");
        ArrayNode selection = null;
        if (previewId != null) {
            if (mode.equals("database") || file != null || (sourceId != null && !sourceId.isBlank())) throw error(HttpStatus.BAD_REQUEST, "Choose the previewed file or another JSON source.");
            if (selectedRows != null) {
                if (limit != null || balanced) throw error(HttpStatus.BAD_REQUEST, "Choose individual listings or a listing limit.");
                selection = listings.validateRows(previewId, asset, selectedRows);
            }
            file = new PathUpload(listings.source(previewId));
        } else if (selectedRows != null) throw error(HttpStatus.BAD_REQUEST, "Preview the JSON file before selecting listings.");
        if (limit != null && (limit < 1 || limit > 1000000)) throw error(HttpStatus.BAD_REQUEST, "Listing limit must be between 1 and 1,000,000.");
        if (balanced && (!mode.equals("database") || limit != null)) throw error(HttpStatus.BAD_REQUEST, "Balanced sampling requires Database QA without a listing limit.");
        if (activeId != null) throw error(HttpStatus.CONFLICT, "Another QA run is active. Wait for it to finish or cancel it.");
        if (!Files.isRegularFile(project.resolve("main.py")) || !Files.isRegularFile(bridge)) throw error(HttpStatus.SERVICE_UNAVAILABLE, "The QA engine or bridge could not be found. Check server configuration.");
        Path source = null;
        String name = "Database discovery";
        boolean uploaded = file != null && !file.isEmpty();
        if (mode.equals("database") && (uploaded || (sourceId != null && !sourceId.isBlank()))) throw error(HttpStatus.BAD_REQUEST, "Database QA does not accept a JSON file.");
        if (!mode.equals("database")) {
            if (uploaded && sourceId != null && !sourceId.isBlank()) throw error(HttpStatus.BAD_REQUEST, "Choose an uploaded file or an existing file.");
            if (uploaded) {
                name = safeName(file.getOriginalFilename());
                validateFileSize(file.getSize());
            } else {
                source = sourcePaths(mode).get(sourceId);
                if (source == null) throw error(HttpStatus.BAD_REQUEST, "Select or upload a JSON file.");
                name = safeName(source.getFileName().toString());
                validateFileSize(Files.size(source));
            }
        }
        String id = "RUN-" + UUID.randomUUID().toString().substring(0, 8).toUpperCase();
        Path dir = runtime.resolve(id);
        Files.createDirectories(dir.resolve("artifacts"));
        Path input = null;
        if (!mode.equals("database")) {
            Files.createDirectories(dir.resolve("input"));
            input = dir.resolve("input").resolve(name);
            if (uploaded) { try (InputStream in = file.getInputStream()) { Files.copy(in, input); } }
            else Files.copy(source, input);
        }
        ObjectNode run = json.createObjectNode();
        run.put("id", id).put("filename", name).put("mode", mode).put("asset", asset).put("status", "QUEUED")
                .put("startedAt", Instant.now().toString()).put("balanced", balanced);
        if (input != null) run.put("fileBytes", Files.size(input)).put("fileSha256", fileDigest(input));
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
                if (TERMINAL.contains(run.path("status").asText())) return;
                run.put("status", "RUNNING");
                args = new ArrayList<>(List.of(python, "-u", bridge.toString(), "--project", project.toString(), "--output", runtime.resolve(id).resolve("artifacts").toString(), "--run-id", id, "--mode", run.path("mode").asText(), "--asset", run.path("asset").asText()));
                if (input != null) args.addAll(List.of("--file", input.toString()));
                if (limit != null) args.addAll(List.of("--limit", limit.toString()));
                if (run.has("selectedRows")) args.addAll(List.of("--listing-rows-file", runtime.resolve(id).resolve("listing_rows.json").toString()));
                if (balanced) args.add("--balanced");
                if (run.path("replaySelection").asBoolean()) args.addAll(List.of("--selection-file", runtime.resolve(id).resolve("selection.json").toString()));
                if (run.has("inheritedIgnoreCount")) args.addAll(List.of("--accepted-findings-file", runtime.resolve(id).resolve("review/inherited-ignores.json").toString()));
                if (resumeFrom != null) args.addAll(List.of("--resume-from", resumeFrom));
                ProcessBuilder builder = new ProcessBuilder(args).directory(project.toFile()).redirectErrorStream(true);
                builder.environment().put("PYTHONIOENCODING", "utf-8");
                builder.environment().put("BARKR_ENV_OVERRIDE", "1");
                process = builder.start();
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
                ObjectNode run = requireRun(id);
                if (!TERMINAL.contains(run.path("status").asText()) && !recoverCompletedLoad(run, runtime.resolve(id))) fail(run, "The QA process ended without a result (exit " + exit + "). Check the execution log.");
                else if (exit != 0 && !run.path("status").asText().equals("CANCELLED")) fail(run, run.path("error").asText("The QA process failed."));
                persistQuietly(run);
            }
        } catch (Exception ex) {
            synchronized (this) { ObjectNode run = requireRun(id); if (!run.path("status").asText().equals("CANCELLED")) { fail(run, "Unable to execute QA: " + ex.getMessage()); persistQuietly(run); } }
        } finally {
            if (deadline != null) deadline.cancel(false);
            synchronized (this) { if (id.equals(activeId)) { activeId = null; process = null; } }
        }
    }

    synchronized void accept(String id, String line) throws IOException {
        ObjectNode run = requireRun(id);
        if (TERMINAL.contains(run.path("status").asText())) return;
        JsonNode event;
        try { event = json.readTree(line); } catch (Exception e) { log(run, line); return; }
        if (event == null || !event.isObject()) { log(run, line); return; }
        switch (event.path("type").asText()) {
            case "stage" -> {
                for (JsonNode s : run.withArray("stages")) if (s.path("id").asText().equals(event.path("name").asText())) {
                    ((ObjectNode) s).put("status", event.path("status").asText()).put("message", event.path("message").asText());
                    log(run, s.path("label").asText() + ": " + event.path("status").asText() + " — " + event.path("message").asText());
                }
            }
            case "log" -> log(run, event.path("message").asText());
            case "database" -> run.put("databaseName", event.path("name").asText());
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
        if (Files.isDirectory(old)) try (Stream<Path> files = Files.walk(old, 12)) {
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
        String name = legacy ? path.getFileName().toString() : reportFilename(requireRun(runId), path.getFileName().toString());
        reportNames.put(id, name);
        Path evidence = path.resolveSibling("evidence.json");
        boolean hasJson = Set.of("detailed_report.csv", "database_qa.csv", "qa_findings.csv").contains(path.getFileName().toString()) && Files.isRegularFile(evidence) && !Files.isSymbolicLink(evidence);
        if (hasJson) reportJsonSources.put(id, evidence);
        return json.createObjectNode().put("id", id).put("name", name).put("runId", runId).put("source", source).put("type", type)
                .put("status", status).put("asset", asset).put("bytes", Files.size(path)).put("createdAt", Files.getLastModifiedTime(path).toInstant().toString()).put("legacy", legacy).put("hasJson", hasJson);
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
        if (!stageReportType(requestedName).isEmpty()) return stageReportPreview(path);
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

    @PreDestroy public synchronized void close() { stopProcess(); executor.shutdownNow(); timer.shutdownNow(); }
}

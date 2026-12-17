package com.barkr.portal;

import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.multipart.MultipartFile;
import org.springframework.web.server.ResponseStatusException;

import java.io.IOException;
import java.nio.file.*;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Instant;
import java.util.*;

@Service
public class MappingService {
    static final long MAX_BYTES = 5 * 1024 * 1024;
    private final QaService qa;
    private final ObjectMapper json;
    public MappingService(QaService qa, ObjectMapper json) { this.qa = qa; this.json = json; }

    private Path target(String name) throws IOException {
        if (name == null || name.length() > 100 || !name.matches("[A-Za-z0-9][A-Za-z0-9_.-]*\\.json") || name.contains(".."))
            throw error(HttpStatus.BAD_REQUEST, "Choose an existing JSON mapping file.");
        Path root = qa.projectDirectory().resolve("config/sot_feature_rules").toAbsolutePath().normalize();
        Path path = root.resolve(name);
        if (!Files.isDirectory(root) || Files.isSymbolicLink(root) || !Files.isRegularFile(path, LinkOption.NOFOLLOW_LINKS))
            throw error(HttpStatus.NOT_FOUND, "Mapping file not found.");
        if (!root.toRealPath().startsWith(qa.projectDirectory().toRealPath()) || !path.toRealPath().startsWith(root.toRealPath()))
            throw error(HttpStatus.BAD_REQUEST, "Invalid mapping path.");
        return path;
    }

    public byte[] download(String name) throws IOException {
        synchronized (qa) {
            Path path = target(name);
            if (Files.size(path) > MAX_BYTES) throw error(HttpStatus.PAYLOAD_TOO_LARGE, "Mapping files must be 5 MB or smaller.");
            return Files.readAllBytes(path);
        }
    }

    public ObjectNode replace(String name, String version, MultipartFile upload) throws IOException {
        if (qa.managedConfig()) throw error(HttpStatus.CONFLICT, "Mappings are managed by the deployment. Change the file in git and deploy it.");
        synchronized (qa) {
            if (!qa.health().path("activeRun").isNull()) throw error(HttpStatus.CONFLICT, "Wait for the active pipeline to finish before replacing mappings.");
            Path path = target(name);
            if (upload == null || upload.isEmpty() || upload.getOriginalFilename() == null || !upload.getOriginalFilename().toLowerCase(Locale.ROOT).endsWith(".json"))
                throw error(HttpStatus.BAD_REQUEST, "Choose a non-empty JSON file.");
            if (upload.getSize() > MAX_BYTES) throw error(HttpStatus.PAYLOAD_TOO_LARGE, "Mapping files must be 5 MB or smaller.");
            if (Files.size(path) > MAX_BYTES) throw error(HttpStatus.PAYLOAD_TOO_LARGE, "Mapping files must be 5 MB or smaller.");
            byte[] original = Files.readAllBytes(path);
            if (!hash(original).equals(version)) throw error(HttpStatus.CONFLICT, "This mapping changed. Refresh the mappings before replacing it.");
            byte[] replacement = upload.getBytes();
            if (replacement.length > MAX_BYTES) throw error(HttpStatus.PAYLOAD_TOO_LARGE, "Mapping files must be 5 MB or smaller.");
            validate(name, replacement);
            Path backupRoot = qa.runtimeDirectory().resolve("configuration-backups/mappings");
            Files.createDirectories(backupRoot);
            Path backup = backupRoot.resolve(name.replace(".json", "") + "-" + Instant.now().toEpochMilli() + "-" + UUID.randomUUID() + ".json");
            Files.write(backup, original, StandardOpenOption.CREATE_NEW);
            Path temporary = Files.createTempFile(path.getParent(), ".mapping-", ".tmp");
            try {
                Files.write(temporary, replacement, StandardOpenOption.TRUNCATE_EXISTING);
                if (!hash(Files.readAllBytes(path)).equals(version)) throw error(HttpStatus.CONFLICT, "This mapping changed. Refresh the mappings before replacing it.");
                // A reader sees either the complete old file or the complete new file.
                try { Files.move(temporary, path, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE); }
                catch (AtomicMoveNotSupportedException ex) { throw error(HttpStatus.SERVICE_UNAVAILABLE, "This filesystem cannot replace mappings atomically. The existing mapping was retained."); }
            } finally { Files.deleteIfExists(temporary); }
            return json.createObjectNode().put("name", name).put("bytes", replacement.length).put("sha256", hash(replacement));
        }
    }

    private void validate(String name, byte[] content) throws IOException {
        JsonNode document;
        try {
            document = json.reader().with(JsonParser.Feature.STRICT_DUPLICATE_DETECTION).with(DeserializationFeature.FAIL_ON_TRAILING_TOKENS).readTree(content);
        } catch (JsonProcessingException ex) {
            String location = ex.getLocation() == null ? "" : " at line " + ex.getLocation().getLineNr() + ", column " + ex.getLocation().getColumnNr();
            throw error(HttpStatus.BAD_REQUEST, "Invalid JSON" + location + ". Correct the file and try again.");
        }
        if (document == null || !document.isObject()) throw error(HttpStatus.BAD_REQUEST, "A mapping must contain a JSON object.");
        if (name.equals("index.json")) { validateIndex(document); return; }
        String asset = name.substring(0, name.length() - 5);
        if (!document.path("asset_type").isTextual() || !asset.equalsIgnoreCase(document.path("asset_type").asText()))
            throw error(HttpStatus.BAD_REQUEST, "The asset_type must match " + name + ".");
        JsonNode features = document.path("features"), mappings = document.path("mappings");
        if ((!features.isMissingNode() && !features.isObject()) || (!mappings.isMissingNode() && !mappings.isNull() && !mappings.isArray()))
            throw error(HttpStatus.BAD_REQUEST, "Use an object for features and an array for mappings.");
        if (!(features.isObject() && !features.isEmpty()) && !(mappings.isArray() && !mappings.isEmpty()))
            throw error(HttpStatus.BAD_REQUEST, "The file must include non-empty features or mappings.");
        if (features.isObject()) for (JsonNode entry : features) validateEntry(entry);
        if (mappings.isArray()) for (JsonNode entry : mappings) validateEntry(entry);
    }

    private void validateEntry(JsonNode entry) {
        if (!entry.isObject()) throw error(HttpStatus.BAD_REQUEST, "Each feature and mapping must be a JSON object.");
        for (String field : List.of("json_key", "db_table", "db_column", "db_column_normalized", "db_data_type", "data_type", "json_data_type"))
            if (entry.hasNonNull(field) && !entry.path(field).isTextual()) throw error(HttpStatus.BAD_REQUEST, field + " must be text or null.");
        if (entry.hasNonNull("rules") && (!entry.path("rules").isArray() || !allText(entry.path("rules"))))
            throw error(HttpStatus.BAD_REQUEST, "Feature rules must be an array of text values.");
        if (entry.hasNonNull("allowed_values") && !entry.path("allowed_values").isArray())
            throw error(HttpStatus.BAD_REQUEST, "allowed_values must be an array or null.");
    }

    private void validateIndex(JsonNode document) throws IOException {
        JsonNode files = document.path("asset_rule_files");
        if (!files.isArray() || files.isEmpty() || !allText(files)) throw error(HttpStatus.BAD_REQUEST, "index.json must contain an asset_rule_files array of filenames.");
        Set<String> names = new HashSet<>();
        for (JsonNode file : files) {
            String name = file.asText();
            if (name.equals("index.json") || !names.add(name)) throw error(HttpStatus.BAD_REQUEST, "The mapping index must list distinct asset files.");
            target(name);
        }
        if (!document.path("asset_count").isIntegralNumber() || !document.path("asset_count").canConvertToInt() || document.path("asset_count").asInt() != files.size())
            throw error(HttpStatus.BAD_REQUEST, "asset_count must match the number of asset_rule_files.");
        for (String field : List.of("source_workbooks", "process_workbooks", "updated_rule_files"))
            if (document.has(field) && (!document.path(field).isArray() || !allText(document.path(field))))
                throw error(HttpStatus.BAD_REQUEST, field + " must be an array of text values.");
    }

    private static boolean allText(JsonNode array) { for (JsonNode value : array) if (!value.isTextual() || value.asText().isBlank()) return false; return true; }
    static String hash(byte[] content) {
        try { return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(content)); }
        catch (NoSuchAlgorithmException ex) { throw new IllegalStateException(ex); }
    }
    private static ResponseStatusException error(HttpStatus status, String message) { return new ResponseStatusException(status, message); }
}

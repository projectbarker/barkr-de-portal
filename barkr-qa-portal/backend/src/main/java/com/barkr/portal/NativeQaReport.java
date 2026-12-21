package com.barkr.portal;

import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.core.JsonToken;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.io.*;
import java.nio.channels.Channels;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.nio.file.attribute.BasicFileAttributes;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;

/** Portal-only, streaming presentation. Never loads entire ID arrays or changes QA evidence. */
final class NativeQaReport {
    static final List<String> COLUMNS = List.of("problematic_key", "issue", "affected_ids");
    static final int ROWS_PER_PAGE = 25, IDS_PER_PAGE = 100;
    private static final Map<Path, Object> INDEX_LOCKS = new ConcurrentHashMap<>();
    private final ObjectMapper json;
    record Finding(String problematicKey, String issue, long offset, int count) {}
    record Index(Path ids, List<Finding> findings, String key) {}

    NativeQaReport(ObjectMapper json) { this.json = json; }
    private Path cache(Path source) { return source.getParent().getParent().resolve("portal_reports"); }

    private Index index(Path source, Path cache) throws IOException {
        BasicFileAttributes before = Files.readAttributes(source, BasicFileAttributes.class);
        String version = source.toAbsolutePath() + ":" + before.size() + ":" + before.lastModifiedTime();
        String key = UUID.nameUUIDFromBytes(version.getBytes(StandardCharsets.UTF_8)).toString();
        Files.createDirectories(cache);
        if (Files.isSymbolicLink(cache)) throw new IOException("Report cache must not be a symbolic link.");
        Path metadata = cache.resolve("native-index-v2-" + key + ".json");
        Path ids = cache.resolve("native-ids-v2-" + key + ".jsonl");
        synchronized (INDEX_LOCKS.computeIfAbsent(metadata.toAbsolutePath(), ignored -> new Object())) {
            if (!Files.isRegularFile(metadata) || !Files.isRegularFile(ids)) buildIndex(source, before, metadata, ids);
        }
        if (Files.isSymbolicLink(metadata) || Files.isSymbolicLink(ids)) throw new IOException("Invalid report cache.");
        Finding[] findings = json.readValue(metadata.toFile(), Finding[].class);
        return new Index(ids, List.of(findings), key);
    }

    private void buildIndex(Path source, BasicFileAttributes before, Path metadata, Path ids) throws IOException {
        Path tempIds = Files.createTempFile(ids.getParent(), "native-ids-", ".tmp");
        Path tempMetadata = Files.createTempFile(ids.getParent(), "native-index-", ".tmp");
        List<Finding> findings = new ArrayList<>();
        try {
            try (OutputStream output = new BufferedOutputStream(Files.newOutputStream(tempIds));
                 JsonParser parser = json.getFactory().createParser(source.toFile())) {
                if (parser.nextToken() != JsonToken.START_ARRAY) throw new IOException("QA report must be the original JSON array.");
                long offset = 0;
                while (parser.nextToken() != JsonToken.END_ARRAY) {
                    if (parser.currentToken() != JsonToken.START_OBJECT) throw new IOException("Each finding must be an object.");
                    String key = null, issue = null;
                    int count = 0;
                    long start = offset;
                    Set<String> seen = new HashSet<>();
                    while (parser.nextToken() != JsonToken.END_OBJECT) {
                        if (parser.currentToken() != JsonToken.FIELD_NAME) throw new IOException("Invalid QA report object.");
                        String field = parser.currentName();
                        if (!seen.add(field)) throw new IOException("Duplicate QA report field: " + field);
                        JsonToken token = parser.nextToken();
                        if (field.equals("problematic_key") || field.equals("issue")) {
                            if (token != JsonToken.VALUE_STRING) throw new IOException("QA report key and issue must be strings.");
                            if (field.equals("problematic_key")) key = parser.getText(); else issue = parser.getText();
                        } else if (field.equals("affected_ids")) {
                            if (token != JsonToken.START_ARRAY) throw new IOException("affected_ids must be an array.");
                            while (parser.nextToken() != JsonToken.END_ARRAY) {
                                if (parser.currentToken() != JsonToken.VALUE_STRING) throw new IOException("affected_ids must contain string IDs.");
                                byte[] line = (json.writeValueAsString(parser.getText()) + "\n").getBytes(StandardCharsets.UTF_8);
                                output.write(line); offset += line.length; count++;
                            }
                        } else parser.skipChildren();
                    }
                    if (key == null || issue == null || !seen.contains("affected_ids")) throw new IOException("Missing original QA report fields.");
                    findings.add(new Finding(key, issue, start, count));
                }
                if (parser.nextToken() != null) throw new IOException("Unexpected content after QA report.");
            }
            BasicFileAttributes after = Files.readAttributes(source, BasicFileAttributes.class);
            if (before.size() != after.size() || !before.lastModifiedTime().equals(after.lastModifiedTime()))
                throw new IOException("QA report is still being written. Try again after it finishes.");
            json.writeValue(tempMetadata.toFile(), findings);
            Files.move(tempIds, ids, StandardCopyOption.REPLACE_EXISTING);
            Files.move(tempMetadata, metadata, StandardCopyOption.REPLACE_EXISTING);
        } finally { Files.deleteIfExists(tempIds); Files.deleteIfExists(tempMetadata); }
    }

    private BufferedReader reader(Index index, Finding finding) throws IOException {
        FileChannel channel = FileChannel.open(index.ids(), StandardOpenOption.READ);
        try { channel.position(finding.offset()); return new BufferedReader(Channels.newReader(channel, StandardCharsets.UTF_8)); }
        catch (IOException | RuntimeException ex) { channel.close(); throw ex; }
    }

    Path csv(Path source, Path cache) throws IOException { return csv(source, cache, false); }
    Path spreadsheetCsv(Path source, Path cache) throws IOException { return csv(source, cache, true, Set.of()); }
    Path spreadsheetCsv(Path source, Path cache, Set<String> ignored) throws IOException { return csv(source, cache, true, ignored); }

    private Path csv(Path source, Path cache, boolean spreadsheet) throws IOException {
        return csv(source, cache, spreadsheet, Set.of());
    }
    private Path csv(Path source, Path cache, boolean spreadsheet, Set<String> ignored) throws IOException {
        Index index = index(source, cache);
        Path target = cache.resolve((spreadsheet ? "native-sheet-v3-" : "native-qa-v2-") + index.key() + suffix(ignored) + ".csv");
        synchronized (INDEX_LOCKS.computeIfAbsent(target.toAbsolutePath(), unused -> new Object())) {
        if (Files.isRegularFile(target) && !Files.isSymbolicLink(target)) return target;
        Path temporary = Files.createTempFile(cache, "native-csv-", ".tmp");
        try {
            try (Writer out = Files.newBufferedWriter(temporary, StandardCharsets.UTF_8)) {
                out.write("problematic_key,issue,affected_ids\r\n");
                for (Finding finding : index.findings()) {
                    if (ignored.contains(IssueIgnoreStore.key(finding.problematicKey(), finding.issue()))) continue;
                    try (BufferedReader input = reader(index, finding)) {
                        if (spreadsheet) {
                            if (finding.count() == 0) writeRow(out, finding, "", true);
                            for (int i = 0; i < finding.count(); i++) writeRow(out, finding, json.readValue(requiredLine(input), String.class), i == 0);
                        } else {
                            writeCell(out, finding.problematicKey()); out.write(','); writeCell(out, finding.issue()); out.write(",\"[");
                            for (int i = 0; i < finding.count(); i++) {
                                if (i > 0) out.write(',');
                                out.write(requiredLine(input).replace("\"", "\"\""));
                            }
                            out.write("]\"\r\n");
                        }
                    }
                }
            }
            Files.move(temporary, target, StandardCopyOption.REPLACE_EXISTING);
            return target;
        } finally { Files.deleteIfExists(temporary); }
        }
    }

    private static String requiredLine(BufferedReader reader) throws IOException {
        String line = reader.readLine();
        if (line == null) throw new IOException("Incomplete portal ID index. Reopen the report.");
        return line;
    }
    private static void writeCell(Writer out, String value) throws IOException { out.write('"'); out.write(value.replace("\"", "\"\"")); out.write('"'); }
    private static void writeRow(Writer out, Finding finding, String id, boolean first) throws IOException {
        writeCell(out, first ? finding.problematicKey() : ""); out.write(','); writeCell(out, first ? finding.issue() : ""); out.write(','); writeCell(out, id); out.write("\r\n");
    }

    ObjectNode preview(Path source, int page) throws IOException {
        return preview(source, page, Set.of(), false, true);
    }
    ObjectNode preview(Path source, int page, Set<String> ignored, boolean showIgnored) throws IOException {
        return preview(source, page, ignored, showIgnored, false);
    }
    private ObjectNode preview(Path source, int page, Set<String> ignored, boolean showIgnored, boolean strict) throws IOException {
        if (page < 0) throw new IllegalArgumentException("Report page must be zero or greater.");
        Index index = index(source, cache(source));
        List<Integer> visible = new ArrayList<>(); int ignoredCount = 0;
        for (int i = 0; i < index.findings().size(); i++) {
            Finding finding = index.findings().get(i);
            boolean suppressed = ignored.contains(IssueIgnoreStore.key(finding.problematicKey(), finding.issue()));
            if (suppressed) ignoredCount++;
            if (suppressed == showIgnored) visible.add(i);
        }
        int total = visible.size(), pages = Math.max(1, (total + ROWS_PER_PAGE - 1) / ROWS_PER_PAGE);
        if (page >= pages && strict) throw new IllegalArgumentException("Report page is outside the available rows.");
        page = Math.min(page, pages - 1);
        ObjectNode result = json.createObjectNode().put("kind", "native_qa_report").put("page", page).put("pageSize", ROWS_PER_PAGE)
                .put("totalRows", total).put("pages", pages).put("truncated", false).put("sourceVersion", index.key())
                .put("showingIgnored", showIgnored).put("ignoredCount", ignoredCount).put("activeCount", index.findings().size() - ignoredCount);
        ArrayNode columns = result.putArray("columns"); COLUMNS.forEach(columns::add);
        ArrayNode rows = result.putArray("rows"), counts = result.putArray("affectedIdCounts"), indices = result.putArray("rowIndices"), initial = result.putArray("initialIdPages");
        for (int i = page * ROWS_PER_PAGE; i < Math.min((page + 1) * ROWS_PER_PAGE, total); i++) {
            int originalRow = visible.get(i); Finding finding = index.findings().get(originalRow);
            rows.addArray().add(finding.problematicKey()).add(finding.issue()).add(""); counts.add(finding.count()); indices.add(originalRow);
            initial.add(idPage(index, originalRow, 0, ""));
        }
        return result;
    }

    String version(Path source) throws IOException { return index(source, cache(source)).key(); }
    Finding finding(Path source, int row, String expectedVersion) throws IOException {
        Index index = index(source, cache(source));
        if (!index.key().equals(expectedVersion)) throw new IllegalArgumentException("The report changed. Reopen its preview before ignoring findings.");
        if (row < 0 || row >= index.findings().size()) throw new IllegalArgumentException("Finding is outside the report.");
        return index.findings().get(row);
    }
    List<String> columnIssues(Path source, String field, String expectedVersion) throws IOException {
        Index index = index(source, cache(source));
        if (!index.key().equals(expectedVersion)) throw new IllegalArgumentException("The report changed. Reopen its preview before reviewing columns.");
        return index.findings().stream().filter(finding -> finding.problematicKey().equals(field)).map(Finding::issue).distinct().toList();
    }
    private String suffix(Set<String> ignored) { return ignored.isEmpty() ? "" : "-review-" + MappingService.hash(String.join(",", new TreeSet<>(ignored)).getBytes(StandardCharsets.UTF_8)).substring(0, 20); }
    Path acceptedJson(Path source, Set<String> accepted) throws IOException {
        Set<String> excluded = new HashSet<>();
        for (Finding finding : index(source, cache(source)).findings()) {
            String key = IssueIgnoreStore.key(finding.problematicKey(), finding.issue());
            if (!accepted.contains(key)) excluded.add(key);
        }
        return filteredJson(source, excluded);
    }
    Path filteredJson(Path source, Set<String> ignored) throws IOException {
        if (ignored.isEmpty()) return source;
        Index index = index(source, cache(source)); Path target = cache(source).resolve("native-reviewed-" + index.key() + suffix(ignored) + ".json");
        synchronized (INDEX_LOCKS.computeIfAbsent(target.toAbsolutePath(), unused -> new Object())) {
        if (Files.isRegularFile(target) && !Files.isSymbolicLink(target)) return target;
        Path temporary = Files.createTempFile(cache(source), "native-json-", ".tmp");
        try {
            try (var output = json.getFactory().createGenerator(temporary.toFile(), com.fasterxml.jackson.core.JsonEncoding.UTF8)) {
                output.writeStartArray();
                for (Finding finding : index.findings()) {
                    if (ignored.contains(IssueIgnoreStore.key(finding.problematicKey(), finding.issue()))) continue;
                    output.writeStartObject(); output.writeStringField("problematic_key", finding.problematicKey()); output.writeStringField("issue", finding.issue()); output.writeArrayFieldStart("affected_ids");
                    try (BufferedReader input = reader(index, finding)) { for (int i = 0; i < finding.count(); i++) output.writeString(json.readValue(requiredLine(input), String.class)); }
                    output.writeEndArray(); output.writeEndObject();
                }
                output.writeEndArray();
            }
            Files.move(temporary, target, StandardCopyOption.REPLACE_EXISTING); return target;
        } finally { Files.deleteIfExists(temporary); }
        }
    }

    ObjectNode affectedIds(Path source, int row, int page) throws IOException { return affectedIds(source, row, page, ""); }
    ObjectNode affectedIds(Path source, int row, int page, String search) throws IOException { return idPage(index(source, cache(source)), row, page, search == null ? "" : search.strip()); }

    private ObjectNode idPage(Index index, int row, int page, String search) throws IOException {
        if (row < 0 || row >= index.findings().size() || page < 0) throw new IllegalArgumentException("Report row or ID page is outside the report.");
        Finding finding = index.findings().get(row);
        ObjectNode result = json.createObjectNode().put("row", row).put("page", page).put("pageSize", IDS_PER_PAGE).put("unfilteredTotal", finding.count()).put("search", search);
        ArrayNode ids = result.putArray("affected_ids");
        int matched = 0;
        String term = search.toLowerCase(Locale.ROOT);
        try (BufferedReader input = reader(index, finding)) {
            for (int i = 0; i < finding.count(); i++) {
                String line = requiredLine(input);
                if (term.isEmpty()) {
                    if (i >= (long) page * IDS_PER_PAGE && ids.size() < IDS_PER_PAGE) ids.add(json.readValue(line, String.class));
                    matched++;
                    if (ids.size() == IDS_PER_PAGE) { matched = finding.count(); break; }
                } else {
                    String id = json.readValue(line, String.class);
                    if (id.toLowerCase(Locale.ROOT).contains(term)) {
                        if (matched >= (long) page * IDS_PER_PAGE && ids.size() < IDS_PER_PAGE) ids.add(id);
                        matched++;
                    }
                }
            }
        }
        int pages = Math.max(1, (matched + IDS_PER_PAGE - 1) / IDS_PER_PAGE);
        if (page >= pages) throw new IllegalArgumentException("ID page is outside this finding's affected_ids.");
        return result.put("total", matched).put("pages", pages);
    }
}

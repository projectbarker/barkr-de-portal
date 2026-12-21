package com.barkr.portal;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.apache.commons.csv.CSVFormat;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class NativeQaReportTest {
    @TempDir Path temporary;
    final ObjectMapper json = new ObjectMapper();
    final NativeQaReport view = new NativeQaReport(json);

    @Test void rerunSnapshotContainsOnlyAcceptedFindingGroupsWithTheirAffectedIds() throws Exception {
        ArrayNode rows = json.createArrayNode().add(entry("price", "Accepted datatype", 3001)).add(entry("price", "Other failure", 2));
        Path original = source(rows);
        byte[] before = Files.readAllBytes(original);
        var exported = json.readTree(view.acceptedJson(original, java.util.Set.of(IssueIgnoreStore.key("price", "Accepted datatype"))).toFile());
        assertEquals(1, exported.size());
        assertEquals(rows.get(0), exported.get(0));
        assertArrayEquals(before, Files.readAllBytes(original));
    }

    private ObjectNode entry(String key, String issue, int count) {
        ObjectNode row = json.createObjectNode().put("problematic_key", key).put("issue", issue);
        ArrayNode ids = row.putArray("affected_ids");
        for (int i = 0; i < count; i++) ids.add("record-" + i + "-00000000-0000-0000-0000-000000000000");
        return row;
    }

    private Path source(ArrayNode rows) throws Exception {
        Path path = temporary.resolve("original.json");
        Files.writeString(path, json.writerWithDefaultPrettyPrinter().writeValueAsString(rows), StandardCharsets.UTF_8);
        return path;
    }

    @Test void exportsExactlyOneCsvRowPerJsonObjectWithAllIdsAndOriginalText() throws Exception {
        ArrayNode rows = json.createArrayNode();
        rows.add(entry("creation_year_start", "Out of order; expected 25, found 28.\nQuoted \"text\" and Unicode: caf\u00e9 \u6f22", 3001));
        rows.add(entry("creation_year_start", "Another issue for the same key", 2));
        rows.add(entry("edition", "Empty ID list remains an empty array", 0));
        ((ArrayNode) rows.get(1).path("affected_ids")).add(rows.get(1).path("affected_ids").get(0)); // duplicates are data too
        Path source = source(rows);
        byte[] before = Files.readAllBytes(source);
        var modified = Files.getLastModifiedTime(source);
        Path csv = view.csv(source, temporary.resolve("presentation"));
        try (var reader = Files.newBufferedReader(csv, StandardCharsets.UTF_8);
             var parser = CSVFormat.DEFAULT.builder().setHeader().setSkipHeaderRecord(true).get().parse(reader)) {
            assertEquals(List.of("problematic_key", "issue", "affected_ids"), parser.getHeaderNames());
            var records = parser.getRecords();
            assertEquals(rows.size(), records.size());
            for (int i = 0; i < rows.size(); i++) {
                assertEquals(rows.get(i).path("problematic_key").textValue(), records.get(i).get("problematic_key"));
                assertEquals(rows.get(i).path("issue").textValue(), records.get(i).get("issue"));
                assertEquals(rows.get(i).path("affected_ids"), json.readTree(records.get(i).get("affected_ids")));
            }
            assertTrue(records.get(0).get("affected_ids").length() > 32767);
        }
        assertArrayEquals(before, Files.readAllBytes(source));
        assertEquals(modified, Files.getLastModifiedTime(source));
        assertEquals(csv, view.csv(source, temporary.resolve("presentation")));
    }

    @Test void previewsKeepFullIssueTextAndPageObjectsWithoutSendingHugeIdCells() throws Exception {
        ArrayNode rows = json.createArrayNode();
        for (int i = 0; i < 26; i++) rows.add(entry("key-" + i, "Reason ".repeat(500), i == 25 ? 250 : 1));
        Path source = source(rows);
        var first = view.preview(source, 0);
        assertEquals("native_qa_report", first.path("kind").asText());
        assertEquals(25, first.path("rows").size());
        assertEquals(26, first.path("totalRows").asInt());
        assertEquals(2, first.path("pages").asInt());
        assertEquals("Reason ".repeat(500), first.path("rows").get(0).get(1).asText());
        var second = view.preview(source, 1);
        assertEquals(1, second.path("rows").size());
        assertEquals("key-25", second.path("rows").get(0).get(0).asText());
        assertEquals(250, second.path("affectedIdCounts").get(0).asInt());
        assertEquals(100, second.path("initialIdPages").get(0).path("affected_ids").size());
        assertEquals(25, second.path("rowIndices").get(0).asInt());
        assertFalse(second.path("truncated").asBoolean());
    }

    @Test void expandableIdPagesCoverEveryIdInOrderWithoutDroppingDuplicates() throws Exception {
        ArrayNode rows = json.createArrayNode().add(entry("one", "First object", 0)).add(entry("two", "Second object", 251));
        Path source = source(rows);
        ArrayNode all = json.createArrayNode();
        for (int page = 0; page < 3; page++) {
            var result = view.affectedIds(source, 1, page);
            assertEquals(251, result.path("total").asInt());
            assertEquals(3, result.path("pages").asInt());
            assertEquals(page == 2 ? 51 : 100, result.path("affected_ids").size());
            result.path("affected_ids").forEach(all::add);
        }
        assertEquals(rows.get(1).path("affected_ids"), all);
        assertEquals(0, view.affectedIds(source, 0, 0).path("affected_ids").size());
        assertThrows(IllegalArgumentException.class, () -> view.affectedIds(source, 1, 3));
        assertThrows(IllegalArgumentException.class, () -> view.affectedIds(source, 999, 0));
        assertThrows(IllegalArgumentException.class, () -> view.preview(source, -1));
        assertThrows(IllegalArgumentException.class, () -> view.preview(source, 1));
    }

    @Test void emptyOriginalReportHasOnlyExactCsvHeaderAndNoInventedFinding() throws Exception {
        Path source = source(json.createArrayNode());
        Path csv = view.csv(source, temporary.resolve("presentation"));
        assertEquals("problematic_key,issue,affected_ids\r\n", Files.readString(csv));
        assertEquals(0, view.preview(source, 0).path("rows").size());
    }

    @Test void rejectsWrongStructureWithoutModifyingOriginalOrLeavingPartialCsv() throws Exception {
        Path source = temporary.resolve("bad.json");
        Files.writeString(source, "[{\"problematic_key\":\"edition\",\"issue\":\"Bad\",\"affected_ids\":\"not an array\"}]");
        byte[] before = Files.readAllBytes(source);
        assertThrows(java.io.IOException.class, () -> view.csv(source, temporary.resolve("presentation")));
        assertArrayEquals(before, Files.readAllBytes(source));
        try (var files = Files.list(temporary.resolve("presentation"))) { assertEquals(0, files.count()); }
    }

    @Test void spreadsheetDownloadShowsFindingOnceAndKeepsEveryIdOnContinuationRows() throws Exception {
        ArrayNode rows = json.createArrayNode().add(entry("creation_year_start", "Out of order", 3001)).add(entry("empty", "Empty list", 0));
        ((ArrayNode) rows.get(0).path("affected_ids")).add("quoted\"id\nwith Unicode \u6f22");
        Path source = source(rows);
        byte[] before = Files.readAllBytes(source);
        Path csv = view.spreadsheetCsv(source, temporary.resolve("presentation"));
        try (var reader = Files.newBufferedReader(csv); var parser = CSVFormat.DEFAULT.builder().setHeader().setSkipHeaderRecord(true).get().parse(reader)) {
            assertEquals(NativeQaReport.COLUMNS, parser.getHeaderNames());
            var records = parser.getRecords();
            assertEquals(3003, records.size());
            for (int i = 0; i < 3002; i++) {
                assertEquals(i == 0 ? "creation_year_start" : "", records.get(i).get("problematic_key"));
                assertEquals(i == 0 ? "Out of order" : "", records.get(i).get("issue"));
                assertEquals(rows.get(0).path("affected_ids").get(i).asText(), records.get(i).get("affected_ids"));
            }
            assertEquals("empty", records.get(3002).get("problematic_key"));
            assertEquals("", records.get(3002).get("affected_ids"));
        }
        assertArrayEquals(before, Files.readAllBytes(source));
    }

    @Test void spreadsheetContinuationResetsAtEachOriginalFindingEvenWhenKeysMatch() throws Exception {
        Path source = source(json.createArrayNode().add(entry("height", "Expected float", 2)).add(entry("height", "Database numeric rule", 2)));
        Path csv = view.spreadsheetCsv(source, temporary.resolve("presentation"));
        try (var reader = Files.newBufferedReader(csv); var parser = CSVFormat.DEFAULT.builder().setHeader().setSkipHeaderRecord(true).get().parse(reader)) {
            var records = parser.getRecords();
            assertEquals(4, records.size());
            assertEquals("height", records.get(0).get("problematic_key"));
            assertEquals("Expected float", records.get(0).get("issue"));
            assertEquals("", records.get(1).get("problematic_key"));
            assertEquals("height", records.get(2).get("problematic_key"));
            assertEquals("Database numeric rule", records.get(2).get("issue"));
            assertEquals("", records.get(3).get("issue"));
        }
    }

    @Test void idSearchUsesTheEntireFindingAndCanLocateAnIdBeyondTheFirstPage() throws Exception {
        Path source = source(json.createArrayNode().add(entry("one", "Issue", 61502)));
        var page = view.affectedIds(source, 0, 615);
        assertEquals(2, page.path("affected_ids").size());
        var result = view.affectedIds(source, 0, 0, "RECORD-61501-");
        assertEquals(1, result.path("total").asInt());
        assertEquals(61502, result.path("unfilteredTotal").asInt());
        assertTrue(result.path("affected_ids").get(0).asText().startsWith("record-61501-"));
        assertEquals(0, view.affectedIds(source, 0, 0, "not-present").path("total").asInt());
    }

    @Test void ignoringPreservesOriginalRowIndicesAndFiltersBothDownloadFormats() throws Exception {
        ArrayNode findings = json.createArrayNode().add(entry("price", "Expected float", 251)).add(entry("price", "Other rule", 1)).add(entry("team", "Null", 2));
        Path source = source(findings); byte[] original = Files.readAllBytes(source);
        var ignored = java.util.Set.of(IssueIgnoreStore.key("price", "Expected float"));
        var active = view.preview(source, 0, ignored, false);
        assertEquals(2, active.path("totalRows").asInt()); assertEquals(1, active.path("ignoredCount").asInt());
        assertEquals(1, active.path("rowIndices").get(0).asInt()); assertEquals("Other rule", active.path("rows").get(0).get(1).asText());
        var hidden = view.preview(source, 0, ignored, true);
        assertEquals(1, hidden.path("totalRows").asInt()); assertEquals(0, hidden.path("rowIndices").get(0).asInt());
        assertEquals(251, hidden.path("affectedIdCounts").get(0).asInt());
        assertEquals(2, json.readTree(view.filteredJson(source, ignored).toFile()).size());
        try (var reader = Files.newBufferedReader(view.spreadsheetCsv(source, temporary.resolve("filtered"), ignored)); var csv = CSVFormat.DEFAULT.builder().setHeader().setSkipHeaderRecord(true).get().parse(reader)) { assertEquals(3, csv.getRecords().size()); }
        assertEquals(3, view.preview(source, 0, java.util.Set.of(), false).path("totalRows").asInt());
        assertArrayEquals(original, Files.readAllBytes(source));
        assertThrows(IllegalArgumentException.class, () -> view.finding(source, 0, "stale-version"));
        assertEquals("price", view.finding(source, 0, active.path("sourceVersion").asText()).problematicKey());
    }
}

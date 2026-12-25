package com.barkr.portal;

import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.core.JsonToken;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;

/** File-backed listing summaries: previewing a large upload never loads it into browser memory. */
final class ListingPreview {
    private final ObjectMapper json;
    private final Path root;
    static final int PAGE_SIZE = 25;

    ListingPreview(ObjectMapper json, Path runtime) { this.json = json; this.root = runtime.resolve(".listing-previews"); }

    ObjectNode stage(String name, InputStream source) throws IOException { return stage(name, source, null); }

    /** {@code sourceUri} names the Cloud Storage object a file from Existing files came from; null for uploads. */
    ObjectNode stage(String name, InputStream source, String sourceUri) throws IOException {
        String id = UUID.randomUUID().toString();
        Path dir = root.resolve(id);
        Files.createDirectories(dir.resolve("input"));
        try {
            Files.copy(source, dir.resolve("input").resolve(name));
            int count = 0;
            try (JsonParser parser = json.getFactory().createParser(dir.resolve("input").resolve(name).toFile());
                 BufferedWriter summaries = Files.newBufferedWriter(dir.resolve("listings.jsonl"), StandardCharsets.UTF_8)) {
                JsonToken first = parser.nextToken();
                if (first == JsonToken.START_ARRAY) {
                    while (parser.nextToken() != JsonToken.END_ARRAY) {
                        if (parser.currentToken() != JsonToken.START_OBJECT) throw bad("JSON must contain record objects.");
                        writeSummary(summaries, json.readTree(parser), ++count);
                    }
                } else if (first == JsonToken.START_OBJECT) {
                    writeSummary(summaries, json.readTree(parser), ++count);
                } else throw bad("JSON must contain a record object or an array of records.");
                if (parser.nextToken() != null) throw bad("JSON contains unexpected trailing content.");
            }
            if (count == 0) throw bad("The JSON file contains no listings.");
            ObjectNode metadata = json.createObjectNode().put("previewId", id).put("filename", name).put("totalRecords", count);
            if (sourceUri != null) metadata.put("sourceUri", sourceUri);
            RunVisibility.recordStarter(metadata);
            json.writeValue(dir.resolve("metadata.json").toFile(), metadata);
            return metadata;
        } catch (IOException | RuntimeException e) {
            deletePreview(id);
            if (e instanceof com.fasterxml.jackson.core.JacksonException) throw bad("The JSON file could not be read. Check its syntax.");
            throw e;
        }
    }

    private void writeSummary(BufferedWriter writer, JsonNode record, int number) throws IOException {
        String title = "";
        for (String field : List.of("artwork_title", "card_name", "asset_name", "name", "model", "vehicle_model", "series", "asset_number", "description_block")) {
            if (record.path(field).isValueNode() && !record.path(field).asText("").isBlank()) { title = record.path(field).asText(); break; }
        }
        ObjectNode summary = json.createObjectNode().put("rowNumber", number).put("recordId", record.path("ID").asText(""))
                .put("asset", canonicalAsset(record.path("asset_type").asText("")))
                .put("title", title.substring(0, Math.min(title.length(), 240)));
        writer.write(json.writeValueAsString(summary)); writer.newLine();
    }

    ObjectNode page(String id, String asset, String search, int page) throws IOException {
        if (!QaService.ASSETS.contains(asset) || page < 1 || search.length() > 300) throw bad("Invalid listing filter or page.");
        ObjectNode result = metadata(id).deepCopy();
        ArrayNode rows = result.putArray("rows");
        String query = search.strip().toLowerCase(Locale.ROOT);
        long offset = (long)(page - 1) * PAGE_SIZE;
        int matches = 0;
        try (BufferedReader reader = Files.newBufferedReader(directory(id).resolve("listings.jsonl"), StandardCharsets.UTF_8)) {
            String line;
            while ((line = reader.readLine()) != null) {
                JsonNode row = json.readTree(line);
                if (!matchesAsset(row, asset)) continue;
                String text = row.path("recordId").asText() + " " + row.path("title").asText() + " " + row.path("rowNumber").asText();
                if (!text.toLowerCase(Locale.ROOT).contains(query)) continue;
                if (matches >= offset && rows.size() < PAGE_SIZE) rows.add(row);
                matches++;
            }
        }
        return result.put("matchingRecords", matches).put("page", page).put("pageSize", PAGE_SIZE)
                .put("pages", Math.max(1, (matches + PAGE_SIZE - 1) / PAGE_SIZE));
    }

    ArrayNode validateRows(String id, String asset, String selection) throws IOException {
        metadata(id);
        JsonNode requested;
        try { requested = json.readTree(selection); } catch (IOException e) { throw bad("Selected listings must be a JSON array of row numbers."); }
        if (requested == null || !requested.isArray() || requested.isEmpty() || requested.size() > 1000000) throw bad("Select at least one listing (maximum 1,000,000).");
        Set<Integer> remaining = new HashSet<>();
        for (JsonNode row : requested) {
            if (!row.isIntegralNumber() || !row.canConvertToInt() || row.asInt() < 1 || !remaining.add(row.asInt())) throw bad("Selected row numbers must be unique positive integers.");
        }
        try (BufferedReader reader = Files.newBufferedReader(directory(id).resolve("listings.jsonl"), StandardCharsets.UTF_8)) {
            String line;
            while ((line = reader.readLine()) != null) {
                JsonNode row = json.readTree(line);
                if (remaining.contains(row.path("rowNumber").asInt())) {
                    if (!matchesAsset(row, asset)) throw bad("A selected listing does not match the chosen asset type. Select the listings again.");
                    remaining.remove(row.path("rowNumber").asInt());
                }
            }
        }
        if (!remaining.isEmpty()) throw bad("A selected listing is not in this source file. Preview it again.");
        List<Integer> sorted = new ArrayList<>(); requested.forEach(row -> sorted.add(row.asInt())); sorted.sort(Integer::compare);
        return json.valueToTree(sorted);
    }

    private boolean matchesAsset(JsonNode row, String asset) { return asset.equals("all") || row.path("asset").asText().isBlank() || row.path("asset").asText().equals(asset); }
    ObjectNode metadata(String id) throws IOException {
        Path meta = directory(id).resolve("metadata.json");
        if (!Files.isRegularFile(meta)) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Listing preview is unavailable. Preview the file again.");
        ObjectNode metadata = (ObjectNode) json.readTree(meta.toFile());
        if (!RunVisibility.canView(metadata)) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Listing preview is unavailable. Preview the file again.");
        return metadata;
    }
    Path source(String id) throws IOException { return directory(id).resolve("input").resolve(metadata(id).path("filename").asText()); }
    String sourceUri(String id) throws IOException { return metadata(id).path("sourceUri").asText(null); }
    void remove(String id) throws IOException {
        if (!Files.isDirectory(directory(id))) return;
        metadata(id);
        deletePreview(id);
    }
    private void deletePreview(String id) throws IOException {
        Path dir = directory(id);
        if (Files.isDirectory(dir)) try (var paths = Files.walk(dir)) {
            for (Path path : paths.sorted(Comparator.reverseOrder()).toList()) Files.delete(path);
        }
    }
    private Path directory(String id) {
        if (id == null || !id.matches("[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}")) throw bad("Invalid listing preview.");
        return root.resolve(id);
    }
    static String canonicalAsset(String value) {
        String key = value.toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9]", "");
        return switch (key) {
            case "art", "arts", "artwork", "artworks" -> "artwork";
            case "auto", "automobile", "automobiles", "autos", "car", "cars", "vehicle", "vehicles" -> "car";
            case "card", "cards", "collectiblecard", "collectiblecards", "sportscard", "sportscards", "tradingcard", "tradingcards" -> "card";
            case "gpu", "gpus", "graphicsprocessingunit", "graphicsprocessingunits" -> "gpu";
            case "aeroplane", "aeroplanes", "aircraft", "airplane", "airplanes", "jet", "jets", "privatejet", "privatejets" -> "jet";
            case "jewel", "jewelery", "jewellery", "jewelry", "jewels" -> "jewelry";
            case "collectible", "collectibles", "memorabilia" -> "memorabilia";
            case "timepiece", "timepieces", "watch", "watches", "wristwatch", "wristwatches" -> "watch";
            default -> key;
        };
    }
    private static ResponseStatusException bad(String message) { return new ResponseStatusException(HttpStatus.BAD_REQUEST, message); }
}

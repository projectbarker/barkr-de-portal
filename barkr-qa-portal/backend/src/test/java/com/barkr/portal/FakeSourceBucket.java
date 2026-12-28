package com.barkr.portal;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

import java.io.IOException;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.CopyOnWriteArrayList;

/**
 * A local stand-in for the parts of the Cloud Storage JSON API that {@link SourceBucket} uses: paged listing by prefix
 * (with the "/" delimiter leaving out subfolders), media downloads by generation, media uploads that honour
 * {@code ifGenerationMatch=0}, one object's metadata (with its CRC32C and MD5) and deletes that honour
 * {@code ifGenerationMatch}. Tokens name their scope, so tests can tell reads from writes.
 */
final class FakeSourceBucket implements AutoCloseable {
    static final String BUCKET = "example-data";
    record Item(String name, byte[] body, long generation) {}

    final List<Item> items = new CopyOnWriteArrayList<>();
    /** Request URI plus the Authorization header of every call, in order. */
    final List<String> requests = new CopyOnWriteArrayList<>();
    /** When not 200, every request answers with this status. */
    volatile int status = 200;
    /** When not 0, deletes alone answer with this status (as when the portal may read and add but not remove). */
    volatile int deleteStatus = 0;
    private long nextGeneration = 1000;
    private final HttpServer server;
    private final ObjectMapper json = new ObjectMapper();

    FakeSourceBucket() throws IOException {
        server = HttpServer.create(new InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0);
        server.createContext("/", this::handle);
        server.start();
    }

    URI endpoint() { return URI.create("http://127.0.0.1:" + server.getAddress().getPort() + "/"); }
    SourceBucket client(boolean managed) { return new SourceBucket(BUCKET, endpoint(), scope -> scope.endsWith("read_write") ? "write-token" : "read-token", managed); }
    Optional<Item> item(String name) { return items.stream().filter(item -> item.name().equals(name)).findFirst(); }
    FakeSourceBucket add(String name, String body, long generation) { items.add(new Item(name, body.getBytes(StandardCharsets.UTF_8), generation)); return this; }

    private void handle(HttpExchange exchange) throws IOException {
        URI uri = exchange.getRequestURI();
        requests.add(exchange.getRequestMethod() + " " + uri + " " + exchange.getRequestHeaders().getFirst("Authorization"));
        if (status != 200) { respond(exchange, status, "{}".getBytes(StandardCharsets.UTF_8)); return; }
        Map<String, String> query = query(uri.getRawQuery());
        String path = uri.getRawPath(), download = "/download/storage/v1/b/" + BUCKET + "/o/", object = "/storage/v1/b/" + BUCKET + "/o/";
        if (path.startsWith(object)) {
            String name = URLDecoder.decode(path.substring(object.length()), StandardCharsets.UTF_8);
            Optional<Item> item = item(name);
            if (exchange.getRequestMethod().equals("DELETE")) {
                if (deleteStatus != 0) respond(exchange, deleteStatus, "{}".getBytes(StandardCharsets.UTF_8));
                else if (item.isEmpty()) respond(exchange, 404, "{}".getBytes(StandardCharsets.UTF_8));
                else if (query.containsKey("ifGenerationMatch") && !query.get("ifGenerationMatch").equals(String.valueOf(item.get().generation()))) respond(exchange, 412, "{}".getBytes(StandardCharsets.UTF_8));
                else { items.remove(item.get()); exchange.sendResponseHeaders(204, -1); exchange.close(); }
                return;
            }
            if (item.isEmpty()) { respond(exchange, 404, "{}".getBytes(StandardCharsets.UTF_8)); return; }
            byte[] body = item.get().body();
            var crc = new java.util.zip.CRC32C(); crc.update(body);
            String md5;
            try { md5 = Base64.getEncoder().encodeToString(java.security.MessageDigest.getInstance("MD5").digest(body)); }
            catch (java.security.NoSuchAlgorithmException e) { throw new IOException(e); }
            respond(exchange, 200, json.writeValueAsBytes(json.createObjectNode().put("name", name).put("size", String.valueOf(body.length))
                    .put("generation", String.valueOf(item.get().generation())).put("md5Hash", md5)
                    .put("crc32c", Base64.getEncoder().encodeToString(java.nio.ByteBuffer.allocate(4).putInt((int) crc.getValue()).array()))));
            return;
        }
        if (path.equals("/upload/storage/v1/b/" + BUCKET + "/o") && exchange.getRequestMethod().equals("POST") && "media".equals(query.get("uploadType"))) {
            String name = query.get("name");
            byte[] body = exchange.getRequestBody().readAllBytes();
            if ("0".equals(query.get("ifGenerationMatch")) && item(name).isPresent()) { respond(exchange, 412, "{}".getBytes(StandardCharsets.UTF_8)); return; }
            Item created;
            synchronized (this) { created = new Item(name, body, ++nextGeneration); }
            items.add(created);
            respond(exchange, 200, json.writeValueAsBytes(json.createObjectNode().put("name", name).put("size", String.valueOf(body.length))
                    .put("generation", String.valueOf(created.generation())).put("updated", "2026-12-24T10:00:00.000Z")));
            return;
        }
        if (path.equals("/storage/v1/b/" + BUCKET + "/o")) {
            String prefix = query.getOrDefault("prefix", "");
            boolean direct = "/".equals(query.get("delimiter"));
            List<Item> matching = items.stream().filter(item -> item.name().startsWith(prefix)
                    && !(direct && item.name().substring(prefix.length()).contains("/"))).toList();
            // Two objects a page, so callers must follow nextPageToken.
            int from = Integer.parseInt(query.getOrDefault("pageToken", "0")), to = Math.min(matching.size(), from + 2);
            ObjectNode body = json.createObjectNode();
            ArrayNode list = body.putArray("items");
            for (Item item : matching.subList(from, to)) list.addObject().put("name", item.name()).put("size", String.valueOf(item.body().length))
                    .put("generation", String.valueOf(item.generation())).put("updated", "2026-12-18T10:00:00.000Z");
            if (to < matching.size()) body.put("nextPageToken", String.valueOf(to));
            respond(exchange, 200, json.writeValueAsBytes(body));
        } else if (path.startsWith(download) && "media".equals(query.get("alt"))) {
            String name = URLDecoder.decode(path.substring(download.length()), StandardCharsets.UTF_8);
            Optional<Item> item = items.stream().filter(candidate -> candidate.name().equals(name)
                    && String.valueOf(candidate.generation()).equals(query.get("generation"))).findFirst();
            if (item.isPresent()) respond(exchange, 200, item.get().body()); else respond(exchange, 404, "{}".getBytes(StandardCharsets.UTF_8));
        } else respond(exchange, 404, "{}".getBytes(StandardCharsets.UTF_8));
    }

    private static Map<String, String> query(String raw) {
        Map<String, String> values = new HashMap<>();
        if (raw != null) for (String pair : raw.split("&")) {
            int split = pair.indexOf('=');
            if (split > 0) values.put(URLDecoder.decode(pair.substring(0, split), StandardCharsets.UTF_8), URLDecoder.decode(pair.substring(split + 1), StandardCharsets.UTF_8));
        }
        return values;
    }

    private static void respond(HttpExchange exchange, int status, byte[] body) throws IOException {
        exchange.sendResponseHeaders(status, body.length);
        try (OutputStream out = exchange.getResponseBody()) { out.write(body); }
    }

    @Override public void close() { server.stop(0); }
}

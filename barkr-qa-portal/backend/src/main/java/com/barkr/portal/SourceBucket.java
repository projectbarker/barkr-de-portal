package com.barkr.portal;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.google.auth.oauth2.GoogleCredentials;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

import java.io.IOException;
import java.io.InputStream;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutionException;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.zip.CRC32C;

/**
 * The Run page's "Existing files": JSON files in {@code gs://<bucket>/<Asset>/Final_Dataset/} and {@code <Asset>/Pending/}.
 *
 * <p>Pending holds files whose SOT validation passed, waiting for an admin to load them; Final_Dataset holds files already
 * in the database. The portal adds a file to the one that fits a finished run and never replaces one. Its only delete is
 * {@link #removePending}: once a run loaded every record of a Pending file and its copy is in Final_Dataset, that Pending
 * file goes, and only while it holds exactly the loaded bytes. Credentials are Application Default Credentials:
 * {@code gcloud auth application-default login} on a developer's computer, the VM's service account in production
 * (Storage Object Viewer on the bucket, Storage Object User on the Pending folders, Storage Object Creator on the
 * Final_Dataset folders). {@code STORAGE_EMULATOR_HOST} points the portal at a
 * local Cloud Storage emulator instead, without credentials.
 */
@Component
class SourceBucket {
    static final String FINAL = "Final_Dataset", PENDING = "Pending";
    /** The bucket folder of each asset type, in the order the Run page lists them. */
    static final Map<String, String> ASSET_FOLDERS = assetFolders();
    private static final Pattern OBJECT = Pattern.compile("([^/]+)/(" + FINAL + "|" + PENDING + ")/([^/]+\\.json)");
    private static final String READ_ONLY_SCOPE = "https://www.googleapis.com/auth/devstorage.read_only";
    private static final String READ_WRITE_SCOPE = "https://www.googleapis.com/auth/devstorage.read_write";
    /** Room for the largest upload (1 GB) on a slow connection; the request fails rather than waiting forever. */
    private static final Duration UPLOAD_TIMEOUT = Duration.ofMinutes(30);
    /** How long one metadata request or delete may take, and a lookup made for a page refresh. */
    private static final Duration ANSWER_WAIT = Duration.ofSeconds(60), LOOKUP_WAIT = Duration.ofSeconds(10);

    /** One file; {@code generation} pins the exact version that was listed. */
    record SourceObject(String asset, String name, long bytes, long generation, String updated) {
        String fileName() { return name.substring(name.lastIndexOf('/') + 1); }
        /** {@link #FINAL} or {@link #PENDING}. */
        String folder() { return name.split("/")[1]; }
    }

    /** What {@link #removePending} did: removed the file, found it already gone, or kept it because it holds other bytes. */
    enum Removal { REMOVED, ABSENT, KEPT }

    /** An OAuth access token with the given scope, for each request. */
    interface Tokens { String get(String scope) throws IOException; }

    private final String bucket;
    private final URI endpoint;
    private final Tokens tokens;
    private final boolean managed;
    private final ObjectMapper json = new ObjectMapper();
    private final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(15))
            .followRedirects(HttpClient.Redirect.NORMAL).build();

    @Autowired
    SourceBucket(@Value("${portal.source-bucket}") String bucket, @Value("${portal.managed-config:false}") boolean managed,
            @Value("${STORAGE_EMULATOR_HOST:}") String emulator) {
        this(bucket, emulator.isBlank() ? URI.create("https://storage.googleapis.com/") : URI.create(emulator.replaceAll("/*$", "/")),
                emulator.isBlank() ? applicationDefault() : scope -> "emulator", managed);
    }

    SourceBucket(String bucket, URI endpoint, Tokens tokens, boolean managed) {
        if (!bucket.matches("[a-z0-9][a-z0-9._-]{1,220}[a-z0-9]")) throw new IllegalArgumentException("Invalid source bucket name: " + bucket);
        this.bucket = bucket;
        this.endpoint = endpoint;
        this.tokens = tokens;
        this.managed = managed;
    }

    String uri(SourceObject object) { return "gs://" + bucket + "/" + object.name(); }
    String folderUri(String asset, String folder) { return "gs://" + bucket + "/" + ASSET_FOLDERS.get(asset) + "/" + folder + "/"; }
    /** The object name in {@code gs://<bucket>/<name>}, or null for a URI of any other bucket. */
    String objectName(String uri) { String prefix = "gs://" + bucket + "/"; return uri != null && uri.startsWith(prefix) ? uri.substring(prefix.length()) : null; }

    /**
     * Every {@code <Asset>/<folder>/*.json} of a known asset type, ordered by asset type, then name. Each asset's folder
     * is listed by its own prefix, all at once, so the cost follows those folders and not the size of the whole bucket.
     */
    List<SourceObject> list(String folder) {
        if (!Set.of(FINAL, PENDING).contains(folder)) throw new IllegalArgumentException("Unknown folder: " + folder);
        String token = token(READ_ONLY_SCOPE);
        Map<String, CompletableFuture<HttpResponse<InputStream>>> firstPages = new LinkedHashMap<>();
        for (String asset : ASSET_FOLDERS.values()) firstPages.put(asset, send(folderPage(asset, folder, null), token));
        List<SourceObject> found = new ArrayList<>();
        try {
            for (var asset : firstPages.entrySet()) found.addAll(folderFiles(asset.getKey(), folder, readList(asset.getValue()), token));
        } catch (RuntimeException e) {
            // Release the answers not read yet; closing one that was read is harmless.
            firstPages.values().forEach(pending -> pending.thenAccept(response -> { try { response.body().close(); } catch (IOException ignored) { } }));
            throw e;
        }
        return found;
    }

    /** The JSON files directly in one asset's folder, following further pages, sorted by name. */
    private List<SourceObject> folderFiles(String asset, String folder, JsonNode page, String token) {
        List<SourceObject> files = new ArrayList<>();
        while (true) {
            for (JsonNode item : page.path("items")) {
                Matcher match = OBJECT.matcher(item.path("name").asText());
                if (match.matches() && match.group(1).equals(asset) && match.group(2).equals(folder)) files.add(object(item));
            }
            String next = page.path("nextPageToken").asText("");
            if (next.isEmpty()) break;
            page = readList(send(folderPage(asset, folder, next), token));
        }
        files.sort(Comparator.comparing(SourceObject::name));
        return files;
    }

    /** Copies the listed generation to {@code target}; a file replaced since it was listed fails instead of mixing versions. */
    void download(SourceObject object, Path target) {
        String path = "download/storage/v1/b/" + encode(bucket) + "/o/" + encode(object.name()) + "?alt=media&generation=" + object.generation();
        long copied;
        try (InputStream in = body(send(path, token(READ_ONLY_SCOPE)), uri(object) + " changed or was removed. Refresh Existing files and choose it again.", false)) {
            copied = Files.copy(in, target);
        } catch (IOException e) { throw problem("The download of " + uri(object) + " was interrupted. Try again."); }
        if (copied != object.bytes()) throw problem("The download of " + uri(object) + " was incomplete. Try again.");
    }

    /**
     * Adds {@code file} as {@code <Asset>/<folder>/<fileName>}, where {@code folder} is {@link #PENDING} or {@link #FINAL}.
     * Cloud Storage creates it only if no object has that name ({@code ifGenerationMatch=0}), so a file already there is
     * never replaced: then this returns {@code null}.
     */
    SourceObject add(String asset, String folder, String fileName, Path file) {
        String assetFolder = ASSET_FOLDERS.get(asset);
        if (assetFolder == null || !Set.of(FINAL, PENDING).contains(folder) || !fileName.matches("[^/]+\\.json"))
            throw new IllegalArgumentException("Invalid file to add: " + asset + "/" + folder + "/" + fileName);
        String name = assetFolder + "/" + folder + "/" + fileName;
        long bytes;
        HttpRequest request;
        try {
            bytes = Files.size(file);
            request = HttpRequest.newBuilder(endpoint.resolve("upload/storage/v1/b/" + encode(bucket) + "/o?uploadType=media&ifGenerationMatch=0&name="
                            + encode(name) + "&fields=" + encode("name,size,generation,updated")))
                    .timeout(UPLOAD_TIMEOUT).header("Authorization", "Bearer " + token(READ_WRITE_SCOPE)).header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofFile(file)).build();
        } catch (IOException e) { throw problem("The file to send could not be read on the server."); }
        HttpResponse<InputStream> response;
        try { response = http.send(request, HttpResponse.BodyHandlers.ofInputStream()); }
        catch (InterruptedException e) { Thread.currentThread().interrupt(); throw problem("Sending to " + folderUri(asset, folder) + " was interrupted. Refresh the run before trying again."); }
        catch (IOException e) { throw problem("Cloud Storage did not confirm the upload to " + folderUri(asset, folder) + ". Refresh the run before trying again."); }
        if (response.statusCode() == 412) { close(response); return null; }
        try (InputStream in = body(CompletableFuture.completedFuture(response), "The bucket gs://" + bucket + " was not found.", true)) {
            SourceObject created = object(json.readTree(in));
            if (!created.name().equals(name) || created.bytes() != bytes) throw problem("Cloud Storage stored an incomplete copy of " + fileName + ". Ask an admin to check " + folderUri(asset, folder) + ".");
            return created;
        } catch (IOException e) { throw problem("Cloud Storage did not confirm the upload to " + folderUri(asset, folder) + ". Refresh the run before trying again."); }
    }

    /**
     * Removes {@code gs://<bucket>/<name>}, a file in one asset type's Pending folder, when it holds exactly the bytes of
     * {@code loaded}: the same size, CRC32C and (when Cloud Storage has one) MD5. The delete names the generation it
     * checked, so a file replaced in the meantime is never removed. Anything outside a Pending folder is refused.
     */
    Removal removePending(String name, Path loaded) {
        Matcher match = OBJECT.matcher(name);
        if (!match.matches() || !match.group(2).equals(PENDING) || assetOf(match.group(1)) == null)
            throw new IllegalArgumentException("Only a file in a Pending folder can be removed: " + name);
        String token = token(READ_WRITE_SCOPE), where = "gs://" + bucket + "/" + name;
        JsonNode object = describe(name, token);
        if (object == null) return Removal.ABSENT;
        try { if (!sameBytes(object, loaded)) return Removal.KEPT; }
        catch (IOException e) { throw problem("The file this run loaded could not be read on the server, so " + where + " stays in Pending."); }
        HttpResponse<InputStream> deleted = now(HttpRequest.newBuilder(endpoint.resolve("storage/v1/b/" + encode(bucket) + "/o/" + encode(name)
                + "?ifGenerationMatch=" + object.path("generation").asLong())).DELETE().timeout(ANSWER_WAIT), token, where);
        close(deleted);
        return switch (deleted.statusCode()) {
            case 200, 204 -> Removal.REMOVED;
            case 404 -> Removal.ABSENT;
            case 412 -> Removal.KEPT;
            case 401, 403 -> throw problem(managed ? "The portal may not remove files from the Pending folders of gs://" + bucket + ". Grant its service account Storage Object User on those folders."
                    : "Your Google Cloud sign-in may not remove files from gs://" + bucket + ". Sign in with an account that can, using gcloud auth application-default login.");
            default -> throw problem("Cloud Storage answered HTTP " + deleted.statusCode() + " when removing " + where + ". Try again.");
        };
    }

    /** Whether {@code gs://<bucket>/<name>} exists and holds exactly the bytes of {@code file}; false for a null name. */
    /**
     * The file already at {@code <Asset>/<folder>/<fileName>}, when it holds exactly the bytes of {@code file}; otherwise
     * null. Lets a copy whose name is taken by the same file use that file instead of adding a second one.
     */
    SourceObject same(String asset, String folder, String fileName, Path file) {
        String assetFolder = ASSET_FOLDERS.get(asset);
        if (assetFolder == null || !Set.of(FINAL, PENDING).contains(folder)) throw new IllegalArgumentException("Invalid file: " + asset + "/" + folder + "/" + fileName);
        JsonNode object = describe(assetFolder + "/" + folder + "/" + fileName, token(READ_ONLY_SCOPE));
        try { return object != null && sameBytes(object, file) ? object(object) : null; }
        catch (IOException e) { throw problem("The file to send could not be read on the server."); }
    }

    boolean holds(String name, Path file) {
        JsonNode object = name == null ? null : describe(name, token(READ_ONLY_SCOPE));
        try { return object != null && sameBytes(object, file); }
        catch (IOException e) { throw problem("The file this run loaded could not be read on the server."); }
    }

    /**
     * The generation of {@code gs://<bucket>/<name>}, or null when there is no such object (or the name is null). It waits
     * {@link #LOOKUP_WAIT} at most, so a slow bucket does not hold up the page that asked.
     */
    Long generation(String name) {
        JsonNode object = name == null ? null : describe(name, token(READ_ONLY_SCOPE), LOOKUP_WAIT);
        return object == null ? null : object.path("generation").asLong();
    }

    /** One object's size, generation and checksums, or null when there is no such object. */
    private JsonNode describe(String name, String token) { return describe(name, token, ANSWER_WAIT); }

    private JsonNode describe(String name, String token, Duration wait) {
        String where = "gs://" + bucket + "/" + name;
        HttpResponse<InputStream> found = now(HttpRequest.newBuilder(endpoint.resolve("storage/v1/b/" + encode(bucket) + "/o/" + encode(name)
                + "?fields=" + encode("name,size,generation,updated,md5Hash,crc32c"))).GET().timeout(wait), token, where);
        if (found.statusCode() == 404) { close(found); return null; }
        try (InputStream in = body(CompletableFuture.completedFuture(found), "The bucket gs://" + bucket + " was not found.", false)) { return json.readTree(in); }
        catch (IOException e) { throw problem("Cloud Storage did not describe " + where + ". Try again."); }
    }

    private HttpResponse<InputStream> now(HttpRequest.Builder request, String token, String where) {
        try { return http.send(request.header("Authorization", "Bearer " + token).build(), HttpResponse.BodyHandlers.ofInputStream()); }
        catch (InterruptedException e) { Thread.currentThread().interrupt(); throw problem("Checking " + where + " was interrupted. Refresh the run before trying again."); }
        catch (IOException e) { throw problem("Cloud Storage did not answer about " + where + ". Refresh the run before trying again."); }
    }

    /** Cloud Storage keeps a CRC32C of every object and an MD5 of most; both are base64 of the big-endian checksum. */
    static boolean sameBytes(JsonNode object, Path file) throws IOException {
        if (object.path("size").asLong(-1) != Files.size(file)) return false;
        MessageDigest md5;
        try { md5 = MessageDigest.getInstance("MD5"); } catch (NoSuchAlgorithmException e) { throw new IOException(e); }
        CRC32C crc = new CRC32C();
        try (InputStream in = Files.newInputStream(file)) {
            byte[] buffer = new byte[1 << 20];
            for (int read; (read = in.read(buffer)) > 0; ) { md5.update(buffer, 0, read); crc.update(buffer, 0, read); }
        }
        Base64.Encoder base64 = Base64.getEncoder();
        String crc32c = object.path("crc32c").asText(""), md5Hash = object.path("md5Hash").asText("");
        if (crc32c.isEmpty() && md5Hash.isEmpty()) return false;
        return (crc32c.isEmpty() || crc32c.equals(base64.encodeToString(ByteBuffer.allocate(4).putInt((int) crc.getValue()).array())))
                && (md5Hash.isEmpty() || md5Hash.equals(base64.encodeToString(md5.digest())));
    }

    /** One page of a folder's direct children; the "/" delimiter leaves out anything in subfolders. */
    private String folderPage(String asset, String folder, String pageToken) {
        return "storage/v1/b/" + encode(bucket) + "/o?prefix=" + encode(asset + "/" + folder + "/") + "&delimiter=" + encode("/")
                + "&fields=" + encode("items(name,size,generation,updated),nextPageToken") + (pageToken == null ? "" : "&pageToken=" + encode(pageToken));
    }

    private SourceObject object(JsonNode item) {
        String name = item.path("name").asText();
        return new SourceObject(assetOf(name.substring(0, Math.max(0, name.indexOf('/')))), name, item.path("size").asLong(),
                item.path("generation").asLong(), item.path("updated").asText(""));
    }

    private JsonNode readList(CompletableFuture<HttpResponse<InputStream>> pending) {
        try (InputStream in = body(pending, "The bucket gs://" + bucket + " was not found.", false)) { return json.readTree(in); }
        catch (IOException e) { throw problem("Cloud Storage did not send a usable file list. Try again."); }
    }

    private String token(String scope) {
        try { return tokens.get(scope); }
        catch (IOException | RuntimeException e) {
            throw problem(managed ? "The portal could not get Google Cloud credentials from its service account."
                    : "No usable Google Cloud sign-in on this computer. Run gcloud auth application-default login, then try again.");
        }
    }

    private CompletableFuture<HttpResponse<InputStream>> send(String path, String token) {
        HttpRequest request = HttpRequest.newBuilder(endpoint.resolve(path)).timeout(Duration.ofSeconds(60))
                .header("Authorization", "Bearer " + token).GET().build();
        return http.sendAsync(request, HttpResponse.BodyHandlers.ofInputStream());
    }

    private InputStream body(CompletableFuture<HttpResponse<InputStream>> pending, String missing, boolean writing) {
        HttpResponse<InputStream> response;
        try { response = pending.get(); }
        catch (InterruptedException e) { Thread.currentThread().interrupt(); throw problem("Reading Cloud Storage was interrupted. Try again."); }
        catch (ExecutionException e) { throw problem("Cloud Storage did not answer. Check the connection, then try again."); }
        int status = response.statusCode();
        if (status == 200) return response.body();
        close(response);
        throw problem(switch (status) {
            case 401, 403 -> writing
                    ? managed ? "The portal may not add files to gs://" + bucket + ". Grant its service account Storage Object Creator on that bucket."
                              : "Your Google Cloud sign-in may not add files to gs://" + bucket + ". Sign in with an account that can, using gcloud auth application-default login."
                    : managed ? "The portal may not read gs://" + bucket + ". Grant its service account Storage Object Viewer on that bucket."
                              : "Your Google Cloud sign-in may not read gs://" + bucket + ". Sign in with an account that can, using gcloud auth application-default login.";
            case 404 -> missing;
            default -> "Cloud Storage answered HTTP " + status + ". Try again.";
        });
    }

    private static void close(HttpResponse<InputStream> response) {
        try { response.body().close(); } catch (IOException ignored) { /* The status code already says what happened. */ }
    }

    /** 409 so the Run page shows the sentence itself rather than a generic server error. */
    private static ResponseStatusException problem(String message) { return new ResponseStatusException(HttpStatus.CONFLICT, message); }

    private static String assetOf(String folder) {
        for (var entry : ASSET_FOLDERS.entrySet()) if (entry.getValue().equals(folder)) return entry.getKey();
        return null;
    }

    private static String encode(String value) { return URLEncoder.encode(value, StandardCharsets.UTF_8).replace("+", "%20"); }

    private static Map<String, String> assetFolders() {
        Map<String, String> folders = new LinkedHashMap<>();
        folders.put("artwork", "Artwork"); folders.put("watch", "Watch"); folders.put("jewelry", "Jewelry"); folders.put("card", "Card");
        folders.put("car", "Car"); folders.put("jet", "Jet"); folders.put("memorabilia", "Memorabilia"); folders.put("gpu", "GPU");
        return Collections.unmodifiableMap(folders);
    }

    /** Created on first use, so the portal starts without Google credentials and only Existing files and Pending need them. */
    private static Tokens applicationDefault() {
        return new Tokens() {
            private final Map<String, GoogleCredentials> credentials = new HashMap<>();
            @Override public synchronized String get(String scope) throws IOException {
                GoogleCredentials scoped = credentials.get(scope);
                if (scoped == null) credentials.put(scope, scoped = GoogleCredentials.getApplicationDefault().createScoped(scope));
                scoped.refreshIfExpired();
                return scoped.getAccessToken().getTokenValue();
            }
        };
    }
}

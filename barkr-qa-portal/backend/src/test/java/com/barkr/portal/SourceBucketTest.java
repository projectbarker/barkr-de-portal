package com.barkr.portal;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class SourceBucketTest {
    @TempDir Path temporary;

    @Test void listsOnlyFinalDatasetJsonOfKnownAssetsAcrossPagesInRunPageOrder() throws Exception {
        try (var fake = new FakeSourceBucket()) {
            fake.add("Watch/Final_Dataset/watch_weekly.json", "[]", 3)
                .add("Watch/Final_Dataset/watch_daily.json", "[]", 3)
                .add("Watch/Final_Dataset/watch_history.json", "[]", 3)     // three Watch files: two pages
                .add("Benchmarks/Final_Dataset/results.json", "[]", 4)        // not an asset type
                .add("Artwork/Final_Dataset/archive/old.json", "[]", 5)       // in a subfolder
                .add("Artwork/Final_Dataset/notes.txt", "notes", 6)          // not JSON
                .add("Artwork/Raw/artwork.json", "[]", 7)                    // another folder
                .add("GPU/Final_Dataset/gpu_snapshot.json", "[{}]", 8)
                .add("Artwork/Final_Dataset/sot_adjusted_artwork_remapped.json", "[{\"ID\":\"a\"}]", 9);
            List<SourceBucket.SourceObject> files = fake.client(false).list(SourceBucket.FINAL);

            assertEquals(List.of("Artwork/Final_Dataset/sot_adjusted_artwork_remapped.json", "Watch/Final_Dataset/watch_daily.json",
                    "Watch/Final_Dataset/watch_history.json", "Watch/Final_Dataset/watch_weekly.json", "GPU/Final_Dataset/gpu_snapshot.json"),
                    files.stream().map(SourceBucket.SourceObject::name).toList(), "Artwork, Watch, … GPU (the Run page's asset order), then by name");
            var artwork = files.get(0);
            assertEquals("artwork", artwork.asset());
            assertEquals("sot_adjusted_artwork_remapped.json", artwork.fileName());
            assertEquals(12, artwork.bytes());
            assertEquals(9, artwork.generation());
            assertEquals("gs://example-data/Artwork/Final_Dataset/sot_adjusted_artwork_remapped.json", fake.client(false).uri(artwork));
            assertEquals(9, fake.requests.size(), "One request per asset folder, plus Watch's second page");
            assertTrue(fake.requests.stream().anyMatch(request -> request.contains("prefix=Artwork%2FFinal_Dataset%2F&delimiter=%2F")), fake.requests.toString());
            assertTrue(fake.requests.stream().noneMatch(request -> request.contains("Benchmarks")), "Only asset folders are read");
            assertTrue(fake.requests.stream().allMatch(request -> request.startsWith("GET ") && request.endsWith(" Bearer read-token")), "Listing only reads");
        }
    }

    @Test void downloadsTheListedGenerationAndRejectsAChangedOrIncompleteFile() throws Exception {
        try (var fake = new FakeSourceBucket()) {
            fake.add("Card/Final_Dataset/cards.json", "[{\"ID\":\"c1\"}]", 41);
            var bucket = fake.client(false);
            var listed = bucket.list(SourceBucket.FINAL).get(0);

            Path copy = temporary.resolve("cards.json");
            bucket.download(listed, copy);
            assertEquals("[{\"ID\":\"c1\"}]", Files.readString(copy));
            String download = fake.requests.get(fake.requests.size() - 1);
            assertTrue(download.contains("/o/Card%2FFinal_Dataset%2Fcards.json?alt=media&generation=41"), download);

            var replaced = new SourceBucket.SourceObject("card", listed.name(), listed.bytes(), 40, listed.updated());
            var changed = assertThrows(ResponseStatusException.class, () -> bucket.download(replaced, temporary.resolve("changed.json")));
            assertEquals(HttpStatus.CONFLICT, changed.getStatusCode());
            assertTrue(changed.getReason().contains("changed or was removed"), changed.getReason());

            var shorter = new SourceBucket.SourceObject("card", listed.name(), listed.bytes() + 5, listed.generation(), listed.updated());
            var incomplete = assertThrows(ResponseStatusException.class, () -> bucket.download(shorter, temporary.resolve("short.json")));
            assertTrue(incomplete.getReason().contains("incomplete"), incomplete.getReason());
        }
    }

    @Test void explainsSignInAndPermissionProblemsForLocalAndHostedPortals() throws Exception {
        try (var fake = new FakeSourceBucket()) {
            fake.status = 403;
            String local = assertThrows(ResponseStatusException.class, () -> fake.client(false).list(SourceBucket.FINAL)).getReason();
            String hosted = assertThrows(ResponseStatusException.class, () -> fake.client(true).list(SourceBucket.FINAL)).getReason();
            assertTrue(local.contains("gcloud auth application-default login"), local);
            assertTrue(hosted.contains("Storage Object Viewer") && !hosted.contains("gcloud"), hosted);

            Path file = Files.writeString(temporary.resolve("cards.json"), "[]");
            String localWrite = assertThrows(ResponseStatusException.class, () -> fake.client(false).add("card", SourceBucket.PENDING, "cards.json", file)).getReason();
            String hostedWrite = assertThrows(ResponseStatusException.class, () -> fake.client(true).add("card", SourceBucket.PENDING, "cards.json", file)).getReason();
            assertTrue(localWrite.contains("may not add files") && localWrite.contains("gcloud auth application-default login"), localWrite);
            assertTrue(hostedWrite.contains("Storage Object Creator") && !hostedWrite.contains("gcloud"), hostedWrite);

            SourceBucket.Tokens none = scope -> { throw new IOException("The Application Default Credentials are not available."); };
            var noSignIn = assertThrows(ResponseStatusException.class, () -> new SourceBucket(FakeSourceBucket.BUCKET, fake.endpoint(), none, false).list(SourceBucket.FINAL));
            assertEquals(HttpStatus.CONFLICT, noSignIn.getStatusCode(), "409 keeps the sentence visible on the Run page");
            assertTrue(noSignIn.getReason().startsWith("No usable Google Cloud sign-in"), noSignIn.getReason());
            var noAccount = assertThrows(ResponseStatusException.class, () -> new SourceBucket(FakeSourceBucket.BUCKET, fake.endpoint(), none, true).list(SourceBucket.FINAL));
            assertTrue(noAccount.getReason().contains("service account"), noAccount.getReason());
        }
    }

    @Test void listsThePendingFoldersApartFromTheFinalDatasets() throws Exception {
        try (var fake = new FakeSourceBucket()) {
            fake.add("Artwork/Final_Dataset/final.json", "[]", 1).add("Artwork/Pending/waiting.json", "[]", 2)
                .add("Artwork/Pending/old/archived.json", "[]", 3).add("Jet/Pending/jets.json", "[]", 4).add("Artwork/Final/QA_clusters.json", "[]", 5);
            var bucket = fake.client(false);
            var pending = bucket.list(SourceBucket.PENDING);
            assertEquals(List.of("Artwork/Pending/waiting.json", "Jet/Pending/jets.json"), pending.stream().map(SourceBucket.SourceObject::name).toList());
            assertEquals(SourceBucket.PENDING, pending.get(0).folder());
            assertEquals(List.of("Artwork/Final_Dataset/final.json"), bucket.list(SourceBucket.FINAL).stream().map(SourceBucket.SourceObject::name).toList());
            assertEquals("gs://example-data/Jet/Pending/", bucket.folderUri("jet", SourceBucket.PENDING));
            assertThrows(IllegalArgumentException.class, () -> bucket.list("Final"), "Only Final_Dataset and Pending are offered");
        }
    }

    @Test void addsAFileToPendingOrFinalDatasetWithAWriteTokenAndNeverReplacesOne() throws Exception {
        try (var fake = new FakeSourceBucket()) {
            fake.add("Card/Final_Dataset/cards.json", "[\"final\"]", 7);
            var bucket = fake.client(false);
            Path file = Files.writeString(temporary.resolve("cards.json"), "[{\"ID\":\"c1\"}]");

            var created = bucket.add("card", SourceBucket.PENDING, "cards.json", file);
            assertEquals("Card/Pending/cards.json", created.name());
            assertEquals("card", created.asset());
            assertEquals(Files.size(file), created.bytes());
            assertEquals("[{\"ID\":\"c1\"}]", new String(fake.item("Card/Pending/cards.json").orElseThrow().body(), java.nio.charset.StandardCharsets.UTF_8));
            String upload = fake.requests.get(fake.requests.size() - 1);
            assertTrue(upload.startsWith("POST /upload/storage/v1/b/example-data/o?uploadType=media&ifGenerationMatch=0&name=Card%2FPending%2Fcards.json"), upload);
            assertTrue(upload.endsWith(" Bearer write-token"), "Writing asks for a read-write token; reading never does");

            Files.writeString(file, "[{\"ID\":\"changed\"}]");
            assertNull(bucket.add("card", SourceBucket.PENDING, "cards.json", file), "A name that is taken is reported, not overwritten");
            assertEquals("[{\"ID\":\"c1\"}]", new String(fake.item("Card/Pending/cards.json").orElseThrow().body(), java.nio.charset.StandardCharsets.UTF_8));

            // Final_Dataset takes new files the same way, and never has one replaced either.
            assertNull(bucket.add("card", SourceBucket.FINAL, "cards.json", file), "The final dataset already there is kept");
            assertEquals("[\"final\"]", new String(fake.item("Card/Final_Dataset/cards.json").orElseThrow().body(), java.nio.charset.StandardCharsets.UTF_8));
            assertEquals("Card/Final_Dataset/cards_loaded.json", bucket.add("card", SourceBucket.FINAL, "cards_loaded.json", file).name());
            assertEquals("[{\"ID\":\"changed\"}]", new String(fake.item("Card/Final_Dataset/cards_loaded.json").orElseThrow().body(), java.nio.charset.StandardCharsets.UTF_8));

            assertThrows(IllegalArgumentException.class, () -> bucket.add("boat", SourceBucket.PENDING, "cards.json", file));
            assertThrows(IllegalArgumentException.class, () -> bucket.add("card", SourceBucket.PENDING, "../cards.json", file));
            assertThrows(IllegalArgumentException.class, () -> bucket.add("card", "Final", "cards.json", file), "Only the two folders the portal lists");
        }
    }

    @Test void removesOnlyAPendingFileThatHoldsTheLoadedBytesAtTheCheckedGeneration() throws Exception {
        try (var fake = new FakeSourceBucket()) {
            fake.add("Card/Pending/cards.json", "[{\"ID\":\"c1\"}]", 7).add("Card/Pending/other.json", "[{\"ID\":\"c2\"}]", 8)
                .add("Card/Final_Dataset/cards.json", "[{\"ID\":\"c1\"}]", 9);
            var bucket = fake.client(false);
            Path loaded = Files.writeString(temporary.resolve("cards.json"), "[{\"ID\":\"c1\"}]");

            assertEquals(SourceBucket.Removal.KEPT, bucket.removePending("Card/Pending/other.json", loaded), "Other bytes stay");
            assertTrue(fake.item("Card/Pending/other.json").isPresent());
            assertEquals(SourceBucket.Removal.REMOVED, bucket.removePending("Card/Pending/cards.json", loaded));
            assertTrue(fake.item("Card/Pending/cards.json").isEmpty());
            String delete = fake.requests.get(fake.requests.size() - 1);
            assertTrue(delete.startsWith("DELETE /storage/v1/b/example-data/o/Card%2FPending%2Fcards.json?ifGenerationMatch=7 "), delete);
            assertTrue(delete.endsWith(" Bearer write-token"), delete);
            assertEquals(SourceBucket.Removal.ABSENT, bucket.removePending("Card/Pending/cards.json", loaded));

            // Final_Dataset files, other folders and other asset types are never removed: refused before any request.
            int before = fake.requests.size();
            for (String name : List.of("Card/Final_Dataset/cards.json", "Card/Other/cards.json", "Boat/Pending/cards.json", "Card/Pending/../Final_Dataset/cards.json", "Card/Pending/sub/cards.json"))
                assertThrows(IllegalArgumentException.class, () -> bucket.removePending(name, loaded), name);
            assertEquals(before, fake.requests.size());
            assertTrue(fake.item("Card/Final_Dataset/cards.json").isPresent());

            // The hosted portal says which grant is missing.
            fake.add("Card/Pending/cards.json", "[{\"ID\":\"c1\"}]", 10);
            fake.deleteStatus = 403;
            var hosted = assertThrows(ResponseStatusException.class, () -> fake.client(true).removePending("Card/Pending/cards.json", loaded));
            assertTrue(hosted.getReason().contains("Storage Object User"), hosted.getReason());
            var local = assertThrows(ResponseStatusException.class, () -> bucket.removePending("Card/Pending/cards.json", loaded));
            assertTrue(local.getReason().contains("gcloud auth application-default login"), local.getReason());
            assertTrue(fake.item("Card/Pending/cards.json").isPresent());
        }
    }

    @Test void holdsChecksTheBucketItselfForTheExactBytes() throws Exception {
        try (var fake = new FakeSourceBucket()) {
            fake.add("Card/Final_Dataset/cards.json", "[{\"ID\":\"c1\"}]", 7).add("Card/Final_Dataset/other.json", "[{\"ID\":\"c2\"}]", 8);
            var bucket = fake.client(false);
            Path loaded = Files.writeString(temporary.resolve("cards.json"), "[{\"ID\":\"c1\"}]");
            assertTrue(bucket.holds("Card/Final_Dataset/cards.json", loaded));
            assertFalse(bucket.holds("Card/Final_Dataset/other.json", loaded), "Other bytes");
            assertFalse(bucket.holds("Card/Final_Dataset/gone.json", loaded), "No such file");
            assertFalse(bucket.holds(null, loaded), "Another bucket's URI");
            assertTrue(fake.requests.get(fake.requests.size() - 1).endsWith(" Bearer read-token"), "Checking only reads");
            assertNull(bucket.objectName("gs://other-bucket/Card/Final_Dataset/cards.json"));
            assertEquals("Card/Final_Dataset/cards.json", bucket.objectName("gs://example-data/Card/Final_Dataset/cards.json"));
        }
    }

    @Test void comparesBytesByCrc32cAndMd5AsCloudStorageReportsThem() throws Exception {
        var json = new com.fasterxml.jackson.databind.ObjectMapper();
        Path file = Files.writeString(temporary.resolve("a.json"), "hello");
        // gsutil hash -h of "hello": crc32c 9a71bb4c, md5 5d41402abc4b2a76b9719d911017c592.
        String crc = "mnG7TA==", md5 = "XUFAKrxLKna5cZ2REBfFkg==";
        assertTrue(SourceBucket.sameBytes(json.readTree("{\"size\":\"5\",\"crc32c\":\"" + crc + "\",\"md5Hash\":\"" + md5 + "\"}"), file));
        assertTrue(SourceBucket.sameBytes(json.readTree("{\"size\":\"5\",\"crc32c\":\"" + crc + "\"}"), file), "Composite objects have no MD5");
        assertFalse(SourceBucket.sameBytes(json.readTree("{\"size\":\"5\",\"crc32c\":\"AAAAAA==\",\"md5Hash\":\"" + md5 + "\"}"), file));
        assertFalse(SourceBucket.sameBytes(json.readTree("{\"size\":\"5\",\"crc32c\":\"" + crc + "\",\"md5Hash\":\"AAAAAAAAAAAAAAAAAAAAAA==\"}"), file));
        assertFalse(SourceBucket.sameBytes(json.readTree("{\"size\":\"6\",\"crc32c\":\"" + crc + "\"}"), file));
        assertFalse(SourceBucket.sameBytes(json.readTree("{\"size\":\"5\"}"), file), "No checksum, no removal");
    }

    @Test void rejectsAnInvalidBucketName() {
        assertThrows(IllegalArgumentException.class, () -> new SourceBucket("../other", java.net.URI.create("http://127.0.0.1/"), scope -> "t", false));
    }
}

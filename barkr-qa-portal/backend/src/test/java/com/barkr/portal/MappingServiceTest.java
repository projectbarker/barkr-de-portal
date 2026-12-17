package com.barkr.portal;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.http.HttpStatus;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.server.ResponseStatusException;

import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

class MappingServiceTest {
    @TempDir Path temporary;
    final ObjectMapper json = new ObjectMapper();
    final byte[] original = bytes("{\"asset_type\":\"Card\",\"features\":{\"id\":{\"json_key\":\"ID\",\"rules\":[\"uuid\"]}}}\n");
    Path project, directory, runtime;
    QaService qa;
    MappingService service;
    ObjectNode health;

    @BeforeEach void setup() throws Exception {
        project = temporary.resolve("engine"); directory = project.resolve("config/sot_feature_rules"); runtime = temporary.resolve("runtime");
        Files.createDirectories(directory); Files.write(directory.resolve("card.json"), original);
        qa = mock(QaService.class); health = json.createObjectNode().putNull("activeRun");
        when(qa.projectDirectory()).thenReturn(project); when(qa.runtimeDirectory()).thenReturn(runtime); when(qa.health()).thenReturn(health);
        service = new MappingService(qa, json);
    }

    @Test void downloadsPreserveExactBytesAndUseAnAttachmentFilename() throws Exception {
        MockMvc mvc = MockMvcBuilders.standaloneSetup(new MappingController(service)).addFilters(new RequestBoundary()).build();
        mvc.perform(get("/api/configuration/mappings/card.json/download"))
                .andExpect(status().isOk()).andExpect(content().bytes(original)).andExpect(content().contentType("application/json"))
                .andExpect(header().string("ETag", "\"" + MappingService.hash(original) + "\""))
                .andExpect(header().string("Cache-Control", "no-store"));
        String disposition = mvc.perform(get("/api/configuration/mappings/card.json/download")).andReturn().getResponse().getHeader("Content-Disposition");
        assertTrue(disposition.startsWith("attachment;")); assertTrue(disposition.contains("card.json"));
    }

    @Test void multipartPutReplacesTheSelectedMappingAndKeepsTheOriginalBackup() throws Exception {
        byte[] replacement = bytes("{\"asset_type\":\"Card\",\"features\":{\"id\":{\"json_key\":\"ID\",\"rules\":[\"uuid\",\"required_key\"]}}}\n");
        MockMvc mvc = MockMvcBuilders.standaloneSetup(new MappingController(service)).build();
        mvc.perform(multipart("/api/configuration/mappings/card.json").file(upload(replacement)).param("version", MappingService.hash(original)).with(request -> {request.setMethod("PUT"); return request;}))
                .andExpect(status().isOk()).andExpect(jsonPath("$.name").value("card.json"))
                .andExpect(jsonPath("$.bytes").value(replacement.length)).andExpect(jsonPath("$.sha256").value(MappingService.hash(replacement)));
        assertArrayEquals(replacement, Files.readAllBytes(directory.resolve("card.json")));
        try (var backups = Files.list(runtime.resolve("configuration-backups/mappings"))) {
            List<Path> files = backups.toList(); assertEquals(1, files.size()); assertArrayEquals(original, Files.readAllBytes(files.get(0)));
        }
        try (var files = Files.list(directory)) { assertEquals(List.of("card.json"), files.map(path -> path.getFileName().toString()).toList()); }
    }

    @Test void invalidOrIncompatibleJsonCannotReplaceAMapping() throws Exception {
        for (String invalid : List.of("{", "[]", "{}", "{\"asset_type\":\"Watch\",\"features\":{\"id\":{}}}",
                "{\"asset_type\":\"Card\",\"features\":[]}", "{\"asset_type\":\"Card\",\"features\":{\"id\":1}}",
                "{\"asset_type\":\"Card\",\"features\":{\"id\":{\"rules\":\"uuid\"}}}",
                "{\"asset_type\":\"Card\",\"asset_type\":\"Card\",\"features\":{\"id\":{}}}",
                new String(original, StandardCharsets.UTF_8) + "{}")) {
            ResponseStatusException error = assertThrows(ResponseStatusException.class, () -> service.replace("card.json", MappingService.hash(original), upload(bytes(invalid))));
            assertEquals(HttpStatus.BAD_REQUEST, error.getStatusCode()); assertArrayEquals(original, service.download("card.json"));
        }
        assertFalse(Files.exists(runtime.resolve("configuration-backups")));
    }

    @Test void activeRunsAndStaleVersionsBlockReplacement() throws Exception {
        health.put("activeRun", "RUN-ACTIVE");
        assertEquals(HttpStatus.CONFLICT, assertThrows(ResponseStatusException.class, () -> service.replace("card.json", MappingService.hash(original), upload(original))).getStatusCode());
        health.putNull("activeRun");
        Files.writeString(directory.resolve("card.json"), "{}\n");
        assertEquals(HttpStatus.CONFLICT, assertThrows(ResponseStatusException.class, () -> service.replace("card.json", MappingService.hash(original), upload(original))).getStatusCode());
        assertEquals("{}\n", Files.readString(directory.resolve("card.json"))); assertFalse(Files.exists(runtime));
    }

    @Test void invalidPathsAndOversizedOrEmptyUploadsAreRejected() throws Exception {
        for (String name : List.of("../card.json", "..\\card.json", "../.env", "nested/card.json", "card..json"))
            assertEquals(HttpStatus.BAD_REQUEST, assertThrows(ResponseStatusException.class, () -> service.download(name)).getStatusCode());
        assertEquals(HttpStatus.NOT_FOUND, assertThrows(ResponseStatusException.class, () -> service.download("missing.json")).getStatusCode());
        assertEquals(HttpStatus.BAD_REQUEST, assertThrows(ResponseStatusException.class, () -> service.replace("card.json", MappingService.hash(original), upload(new byte[0]))).getStatusCode());
        MockMultipartFile large = new MockMultipartFile("file", "large.json", "application/json", original) { @Override public long getSize() { return MappingService.MAX_BYTES + 1; } };
        assertEquals(HttpStatus.PAYLOAD_TOO_LARGE, assertThrows(ResponseStatusException.class, () -> service.replace("card.json", MappingService.hash(original), large)).getStatusCode());
        assertArrayEquals(original, service.download("card.json"));
    }

    @Test void indexReplacementRequiresExistingAssetFilesAndAnAccurateCount() throws Exception {
        byte[] index = bytes("{\"asset_rule_files\":[\"card.json\"],\"asset_count\":1}"); Files.write(directory.resolve("index.json"), index);
        assertThrows(ResponseStatusException.class, () -> service.replace("index.json", MappingService.hash(index), upload(bytes("{\"asset_rule_files\":[\"card.json\"],\"asset_count\":2}"))));
        assertThrows(ResponseStatusException.class, () -> service.replace("index.json", MappingService.hash(index), upload(bytes("{\"asset_rule_files\":[\"missing.json\"],\"asset_count\":1}"))));
        service.replace("index.json", MappingService.hash(index), upload(index)); assertArrayEquals(index, service.download("index.json"));
    }

    @Test void allNineExistingMappingsCanBeDownloadedAndReplacedWithoutChangingTheirBytes() throws Exception {
        Path source = Path.of("../../barkr-database-qa/config/sot_feature_rules").toAbsolutePath().normalize();
        try (var files = Files.list(source)) { for (Path file : files.filter(path -> path.toString().endsWith(".json")).toList()) Files.copy(file, directory.resolve(file.getFileName()), StandardCopyOption.REPLACE_EXISTING); }
        try (var files = Files.list(directory)) {
            List<Path> mappings = files.toList(); assertEquals(9, mappings.size());
            for (Path path : mappings) {
                byte[] content = service.download(path.getFileName().toString());
                service.replace(path.getFileName().toString(), MappingService.hash(content), upload(content));
                assertArrayEquals(content, Files.readAllBytes(path));
            }
        }
    }

    private static byte[] bytes(String value) { return value.getBytes(StandardCharsets.UTF_8); }
    private static MockMultipartFile upload(byte[] content) { return new MockMultipartFile("file", "updated.json", "application/json", content); }

    @Test void hostedPortalsKeepDownloadsButRefuseReplacements() throws Exception {
        when(qa.managedConfig()).thenReturn(true);
        assertArrayEquals(original, service.download("card.json"));
        byte[] replacement = bytes("{\"asset_type\":\"Card\",\"features\":{}}\n");
        ResponseStatusException error = assertThrows(ResponseStatusException.class, () -> service.replace("card.json", MappingService.hash(original), upload(replacement)));
        assertEquals(HttpStatus.CONFLICT, error.getStatusCode());
        assertArrayEquals(original, Files.readAllBytes(directory.resolve("card.json")));
        assertFalse(Files.exists(runtime.resolve("configuration-backups")));
    }
}

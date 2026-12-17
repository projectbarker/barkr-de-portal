package com.barkr.portal;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;
import java.nio.file.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class DatabaseConfigurationServiceTest {
    @TempDir Path workspace;
    private final ObjectMapper json = new ObjectMapper();

    private QaService qa(boolean active) throws Exception {
        Path portal = Path.of("..").toAbsolutePath().normalize();
        Path python = portal.resolve(".venv/Scripts/python.exe");
        if (!Files.isRegularFile(python)) python = portal.resolve(".venv/bin/python");
        QaService qa = mock(QaService.class);
        when(qa.pythonCommand()).thenReturn(Files.isRegularFile(python) ? python.toString() : "python");
        when(qa.reviewTool()).thenReturn(portal.resolve("bridge/review_tools.py"));
        when(qa.projectDirectory()).thenReturn(workspace.resolve("engine"));
        ObjectNode health = json.createObjectNode();
        if (active) health.put("activeRun", "RUN-ACTIVE"); else health.putNull("activeRun");
        when(qa.health()).thenReturn(health);
        return qa;
    }

    private void environment() throws Exception {
        Files.writeString(workspace.resolve(".env"), "# Preserve comment\nDB_HOST=127.0.0.1\nDB_PORT=5433\nDB_NAME=old-db\nDB_USER=test-user\nDB_PASSWORD=test-secret\nUNRELATED=keep\n");
    }

    @Test void readAndSaveDoNotExposePasswordsAndPreserveOtherSettings() throws Exception {
        environment();
        DatabaseConfigurationService settings = new DatabaseConfigurationService(qa(false), json);
        ObjectNode original = settings.read();
        assertFalse(original.has("password")); assertFalse(original.toString().contains("test-secret"));
        assertTrue(original.path("passwordSet").asBoolean());
        ObjectNode request = original.deepCopy().put("provider", "manual").put("database", "new-db").putNull("password");
        ObjectNode saved = settings.save(request);
        assertEquals("new-db", saved.path("database").asText());
        assertFalse(saved.has("password")); assertNotEquals(original.path("version"), saved.path("version"));
        String content = Files.readString(workspace.resolve(".env"));
        assertTrue(content.contains("# Preserve comment")); assertTrue(content.contains("UNRELATED=keep")); assertTrue(content.contains("DB_PASSWORD='test-secret'"));
    }

    @Test void activePipelinesCannotHaveTheirDatabaseSettingsChanged() throws Exception {
        environment(); String original = Files.readString(workspace.resolve(".env"));
        DatabaseConfigurationService settings = new DatabaseConfigurationService(qa(true), json);
        ResponseStatusException error = assertThrows(ResponseStatusException.class, () -> settings.save(json.createObjectNode()));
        assertEquals(HttpStatus.CONFLICT, error.getStatusCode());
        assertEquals(original, Files.readString(workspace.resolve(".env")));
    }

    @Test void concurrentEnvEditsReturnAConflictWithoutOverwritingThem() throws Exception {
        environment(); DatabaseConfigurationService settings = new DatabaseConfigurationService(qa(false), json);
        ObjectNode request = settings.read().put("provider", "manual").putNull("password");
        Files.writeString(workspace.resolve(".env"), "NEW_SETTING=preserve\n", StandardOpenOption.APPEND);
        ResponseStatusException error = assertThrows(ResponseStatusException.class, () -> settings.save(request));
        assertEquals(HttpStatus.CONFLICT, error.getStatusCode());
        assertTrue(Files.readString(workspace.resolve(".env")).contains("NEW_SETTING=preserve"));
    }

    @Test void hostedPortalsRefuseSavingAndCloudDiscoveryWithoutTouchingTheEnvironment() throws Exception {
        environment(); String original = Files.readString(workspace.resolve(".env"));
        QaService qa = qa(false); when(qa.managedConfig()).thenReturn(true);
        DatabaseConfigurationService settings = new DatabaseConfigurationService(qa, json);
        ResponseStatusException save = assertThrows(ResponseStatusException.class, () -> settings.save(json.createObjectNode().put("provider", "manual")));
        ResponseStatusException catalog = assertThrows(ResponseStatusException.class, () -> settings.catalog("project", "instance"));
        for (ResponseStatusException error : new ResponseStatusException[] {save, catalog}) {
            assertEquals(HttpStatus.CONFLICT, error.getStatusCode()); assertTrue(error.getReason().contains("managed by the deployment"));
        }
        verify(qa, never()).pythonCommand();
        assertEquals(original, Files.readString(workspace.resolve(".env")));
    }
}

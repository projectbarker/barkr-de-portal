package com.barkr.portal;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.userdetails.*;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Instant;
import java.util.Base64;
import java.util.Locale;
import java.util.Set;

@Service
public class PortalUsers implements UserDetailsService {
    private final ObjectMapper json;
    private final Path file, setupFile;
    private final PasswordEncoder passwords = new BCryptPasswordEncoder(12);
    private ArrayNode users;

    public PortalUsers(ObjectMapper json, @Value("${portal.runtime-dir}") String runtime) throws IOException {
        this.json = json;
        Path directory = Path.of(runtime).toAbsolutePath().normalize().resolve("auth");
        Files.createDirectories(directory);
        file = directory.resolve("users.json"); setupFile = directory.resolve("setup-token.txt");
        if (Files.exists(file)) {
            JsonNode saved = json.readTree(file.toFile());
            if (!saved.isArray()) throw new IOException("Invalid portal user store.");
            users = (ArrayNode) saved;
            for (JsonNode user : users) {
                if (!user.hasNonNull("username") || !user.hasNonNull("passwordHash") || !Set.of("ADMIN", "QA").contains(user.path("role").asText())) throw new IOException("Invalid portal user account.");
            }
            if (!users.isEmpty() && activeAdmins(users) == 0) throw new IOException("Portal must retain an enabled administrator.");
        } else users = json.createArrayNode();
        if (setupRequired() && !Files.exists(setupFile)) {
            byte[] secret = new byte[32]; new SecureRandom().nextBytes(secret);
            Files.writeString(setupFile, Base64.getUrlEncoder().withoutPadding().encodeToString(secret), StandardOpenOption.CREATE_NEW);
        } else if (!setupRequired()) Files.deleteIfExists(setupFile);
    }

    PasswordEncoder passwordEncoder() { return passwords; }
    public synchronized boolean setupRequired() { return users.isEmpty(); }
    private static ResponseStatusException error(HttpStatus status, String message) { return new ResponseStatusException(status, message); }
    private static String username(String text) {
        String value = text.trim().toLowerCase(Locale.ROOT);
        if (!value.matches("[a-z0-9][a-z0-9._@+-]{2,63}")) throw error(HttpStatus.BAD_REQUEST, "Use a username of 3–64 letters, numbers, or . _ @ + -.");
        return value;
    }
    private static String role(String value) {
        if (!Set.of("ADMIN", "QA").contains(value)) throw error(HttpStatus.BAD_REQUEST, "Choose Admin or QA access.");
        return value;
    }
    private static long activeAdmins(ArrayNode entries) {
        long count = 0; for (JsonNode user : entries) if (user.path("enabled").asBoolean() && user.path("role").asText().equals("ADMIN")) count++;
        return count;
    }
    private ObjectNode find(String name) {
        for (JsonNode user : users) if (user.path("username").asText().equals(name)) return (ObjectNode) user;
        return null;
    }
    private void persist(ArrayNode next) throws IOException {
        Path temporary = Files.createTempFile(file.getParent(), "users-", ".tmp");
        try {
            json.writerWithDefaultPrettyPrinter().writeValue(temporary.toFile(), next);
            try { Files.move(temporary, file, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE); }
            catch (AtomicMoveNotSupportedException e) { Files.move(temporary, file, StandardCopyOption.REPLACE_EXISTING); }
            users = next;
        } finally { Files.deleteIfExists(temporary); }
    }
    private ObjectNode publicUser(JsonNode user) {
        return json.createObjectNode().put("username", user.path("username").asText()).put("role", user.path("role").asText())
                .put("enabled", user.path("enabled").asBoolean());
    }
    public synchronized ArrayNode list() {
        ArrayNode result = json.createArrayNode(); users.forEach(user -> result.add(publicUser(user))); return result;
    }
    public synchronized ObjectNode publicUser(String name) { ObjectNode user = find(name); return user == null ? null : publicUser(user); }

    public synchronized ObjectNode setup(JsonNode body) throws IOException {
        if (!setupRequired()) throw error(HttpStatus.CONFLICT, "The administrator is already configured. Sign in.");
        String expected = Files.readString(setupFile).trim(), supplied = body.path("setupToken").asText();
        if (!MessageDigest.isEqual(expected.getBytes(StandardCharsets.UTF_8), supplied.getBytes(StandardCharsets.UTF_8))) throw error(HttpStatus.FORBIDDEN, "The setup key is incorrect.");
        ObjectNode result = create(body, "setup", "ADMIN");
        Files.deleteIfExists(setupFile);
        return result;
    }
    public synchronized ObjectNode create(JsonNode body, String actor) throws IOException { return create(body, actor, role(body.path("role").asText("QA"))); }
    private ObjectNode create(JsonNode body, String actor, String access) throws IOException {
        String name = username(body.path("username").asText()), password = body.path("password").asText();
        ActivityLog.detail("targetUser", name);
        if (password.length() < 12 || password.getBytes(StandardCharsets.UTF_8).length > 72) throw error(HttpStatus.BAD_REQUEST, "Use a password of at least 12 characters and no more than 72 UTF-8 bytes.");
        if (find(name) != null) throw error(HttpStatus.CONFLICT, "That username already exists.");
        ArrayNode next = users.deepCopy();
        ObjectNode user = next.addObject().put("username", name).put("passwordHash", passwords.encode(password)).put("role", access).put("enabled", true)
                .put("createdAt", Instant.now().toString()).put("createdBy", actor);
        persist(next);
        ActivityLog.detail("role", access); ActivityLog.detail("enabled", true);
        return publicUser(user);
    }
    public synchronized ObjectNode update(String name, JsonNode body, String actor) throws IOException {
        name = username(name);
        if (find(name) == null) throw error(HttpStatus.NOT_FOUND, "User not found.");
        ActivityLog.detail("targetUser", name);
        ActivityLog.detail("previousRole", find(name).path("role").asText());
        ActivityLog.detail("previousEnabled", find(name).path("enabled").asBoolean());
        if (!body.path("enabled").isBoolean()) throw error(HttpStatus.BAD_REQUEST, "Choose whether the account is enabled.");
        String access = role(body.path("role").asText()); ArrayNode next = users.deepCopy(); ObjectNode changed = null;
        for (JsonNode entry : next) if (entry.path("username").asText().equals(name)) {
            changed = (ObjectNode) entry; changed.put("role", access).put("enabled", body.path("enabled").asBoolean())
                    .put("updatedAt", Instant.now().toString()).put("updatedBy", actor); break;
        }
        if (activeAdmins(next) == 0) throw error(HttpStatus.CONFLICT, "Keep at least one enabled administrator.");
        persist(next);
        ActivityLog.detail("role", access); ActivityLog.detail("enabled", body.path("enabled").asBoolean());
        return publicUser(changed);
    }
    @Override public synchronized UserDetails loadUserByUsername(String name) throws UsernameNotFoundException {
        ObjectNode user = find(name.trim().toLowerCase(Locale.ROOT));
        if (user == null) throw new UsernameNotFoundException("Invalid credentials.");
        return User.withUsername(user.path("username").asText()).password(user.path("passwordHash").asText())
                .roles(user.path("role").asText()).disabled(!user.path("enabled").asBoolean()).build();
    }
}

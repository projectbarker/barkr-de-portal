package com.barkr.portal;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import java.nio.file.*;
import java.util.Set;
import static org.junit.jupiter.api.Assertions.*;

class IssueIgnoreTest {
    @TempDir Path temporary;
    final ObjectMapper json = new ObjectMapper();

    @Test void columnDecisionSavesAndRestoresAllItsIssuesAsOneVersionWithoutChangingOtherColumns() throws Exception {
        var store = new IssueIgnoreStore(json, temporary);
        store.set("RUN-A", "report", "brand", "Missing value", true);
        store.setColumn("RUN-A", "report", "price", java.util.List.of("Wrong type", "Wrong currency", "Wrong type"), true);
        var snapshot = store.read("RUN-A", "report");
        assertEquals(2, snapshot.version()); assertEquals(3, snapshot.ignored().size());
        store.setColumn("RUN-A", "report", "price", java.util.List.of("Wrong type", "Wrong currency"), true);
        assertEquals(2, store.read("RUN-A", "report").version());
        store.setColumn("RUN-A", "report", "price", java.util.List.of("Wrong type", "Wrong currency"), false);
        assertEquals(Set.of(IssueIgnoreStore.key("brand", "Missing value")), store.read("RUN-A", "report").ignored());
        assertEquals(3, store.read("RUN-A", "report").version());
        assertTrue(store.read("RUN-A", "another-report").ignored().isEmpty());
    }

    @Test void decisionsSurviveRestartRemainRunScopedAndCanBeRestored() throws Exception {
        var store = new IssueIgnoreStore(json, temporary);
        store.set("RUN-A", "original", "price", "Wrong type", true);
        store.set("RUN-A", "original", "price", "Wrong type", true);
        var restarted = new IssueIgnoreStore(json, temporary);
        assertTrue(restarted.read("RUN-A", "original").ignored().contains(IssueIgnoreStore.key("price", "Wrong type")));
        assertEquals(1, restarted.read("RUN-A", "original").version());
        assertTrue(restarted.read("RUN-B", "original").ignored().isEmpty());
        assertTrue(restarted.read("RUN-A", "changed-report").ignored().isEmpty());
        restarted.set("RUN-A", "original", "price", "Wrong type", false);
        assertTrue(restarted.read("RUN-A", "original").ignored().isEmpty());
        assertEquals(2, json.readTree(temporary.resolve("RUN-A/review/ignored-issues.json").toFile()).path("history").size());
    }

    @Test void ignoringOneCheckDoesNotHideAnotherFailureInTheSameField() throws Exception {
        var record = (com.fasterxml.jackson.databind.node.ObjectNode) json.readTree("""
          {"status":"FAILED","fields":[{"field":"price","status":"FAILED","checks":[
          {"nativeKey":"price","nativeIssue":"Wrong type","reason":"Type reason","expected":"float"},
          {"nativeKey":"price","nativeIssue":"Wrong currency","reason":"Currency reason","expected":"USD"}]}]}
          """);
        var updated = IgnoredReview.project(record, Set.of(IssueIgnoreStore.key("price", "Wrong type")));
        assertEquals("FAILED", updated.path("status").asText()); assertEquals(1, updated.path("failedCount").asInt());
        var field = updated.path("fields").get(0);
        assertEquals(1, field.path("checks").size()); assertEquals("Currency reason", field.path("reason").asText());
        assertEquals(1, field.path("ignoredChecks").size()); assertEquals(1, updated.path("ignoredFindingCount").asInt());
    }

    @Test void ignoredNestedChecksClearTheirParentFailureWithoutMarkingAnythingPassed() throws Exception {
        var record = (com.fasterxml.jackson.databind.node.ObjectNode) json.readTree("""
          {"status":"FAILED","fields":[
          {"field":"asset_price","sourceColumn":"asset_price","status":"FAILED","reason":"Contains a failed value: asset_price[0].amount","checks":[]},
          {"field":"asset_price[0].amount","status":"FAILED","checks":[{"nativeKey":"asset_price[amount]","nativeIssue":"Expected float. In list item 0.","reason":"Wrong type"}]}]}
          """);
        var updated = IgnoredReview.project(record, Set.of(IssueIgnoreStore.key("asset_price[amount]", "Expected float. In list item 0.")));
        assertEquals("IGNORED", updated.path("status").asText()); assertEquals(0, updated.path("failedCount").asInt()); assertEquals(0, updated.path("passedCount").asInt());
        assertEquals(2, updated.path("ignoredCount").asInt()); assertEquals("", updated.path("fields").get(0).path("reason").asText());
    }
}

package com.barkr.portal;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.springframework.core.io.FileSystemResource;
import org.springframework.http.*;
import org.springframework.web.bind.annotation.*;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;

@RestController
@RequestMapping("/api/runs/{id}")
public class ReviewController {
    private final ReviewService reviews;
    public ReviewController(ReviewService reviews) { this.reviews = reviews; }
    @GetMapping("/review") public ResponseEntity<ObjectNode> review(@PathVariable String id, @RequestParam(defaultValue = "") String query, @RequestParam(defaultValue = "1") int page, @RequestParam(defaultValue = "all") String status) throws IOException {
        ObjectNode result = reviews.reviewAsync(id, query, page, status);
        return result.path("preparing").asBoolean() ? ResponseEntity.accepted().header("Retry-After", "2").body(result) : ResponseEntity.ok(result);
    }
    @PutMapping("/corrections") public ObjectNode save(@PathVariable String id, @RequestBody JsonNode body) throws IOException { return reviews.save(id, body); }
    @PostMapping("/rerun") @ResponseStatus(HttpStatus.ACCEPTED)
    public ObjectNode rerun(@PathVariable String id, @RequestBody JsonNode body) throws IOException { return reviews.rerun(id, body.path("version").asInt(0)); }
    @GetMapping("/corrected-file") public ResponseEntity<FileSystemResource> corrected(@PathVariable String id) throws IOException {
        Path path = reviews.correctedFile(id);
        return ResponseEntity.ok().contentType(MediaType.APPLICATION_JSON)
                .header(HttpHeaders.CONTENT_DISPOSITION, ContentDisposition.attachment().filename(path.getFileName().toString(), StandardCharsets.UTF_8).build().toString())
                .body(new FileSystemResource(path));
    }
}

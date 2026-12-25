package com.barkr.portal;

import com.fasterxml.jackson.databind.node.ObjectNode;
import org.springframework.core.io.FileSystemResource;
import org.springframework.http.*;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MultipartFile;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.util.List;

@RestController
@RequestMapping("/api")
public class PortalController {
    private final QaService service;
    public PortalController(QaService service) { this.service = service; }
    @GetMapping("/health") public ObjectNode health() { return service.visibleHealth(); }
    @GetMapping("/runs") public List<ObjectNode> runs() { return service.listRuns(); }
    @GetMapping("/runs/{id}") public ObjectNode run(@PathVariable String id) { return service.runDetails(id); }
    /** Existing files: folder "final" (each asset's Final_Dataset) or "pending" (files that passed SOT, waiting to be loaded). */
    @GetMapping("/sources") public List<ObjectNode> sources(@RequestParam(defaultValue = "input") String mode,
            @RequestParam(defaultValue = "final") String folder) throws IOException { return service.sources(mode, folder); }
    /** Admins only: files waiting in Pending folders, and how many are new to this admin. */
    @GetMapping("/pending") public ObjectNode pending() throws IOException { return service.pendingNotices(); }
    @PostMapping("/pending/read") public ObjectNode pendingRead() throws IOException { return service.markPendingNoticesRead(); }
    @GetMapping("/configuration") public ObjectNode configuration() throws IOException { return service.configuration(); }
    /** Signed-in users of any role: whether the database that runs use is reachable (read-only SELECT 1). Name only, never the host or credentials. */
    @GetMapping("/database/status") public ObjectNode databaseStatus() { return service.databaseStatus(); }
    @PostMapping(value = "/runs", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    @ResponseStatus(HttpStatus.ACCEPTED)
    public ObjectNode create(@RequestParam String mode, @RequestParam(defaultValue = "all") String asset,
            @RequestParam(required = false) String sourceId, @RequestParam(required = false) MultipartFile file,
            @RequestParam(required = false) Integer limit, @RequestParam(defaultValue = "false") boolean balanced,
            @RequestParam(required = false) String previewId, @RequestParam(required = false) String selectedRows) throws IOException {
        return previewId == null && selectedRows == null ? service.create(mode, asset, sourceId, file, limit, balanced)
                : service.create(mode, asset, sourceId, file, limit, balanced, previewId, selectedRows);
    }
    @PostMapping(value = "/listings/preview", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    public ObjectNode previewListings(@RequestParam(defaultValue = "load") String mode, @RequestParam(required = false) String sourceId,
            @RequestParam(required = false) MultipartFile file) throws IOException { return service.previewListings(mode, sourceId, file); }
    @GetMapping("/listings/preview/{id}")
    public ObjectNode listingPage(@PathVariable String id, @RequestParam(defaultValue = "all") String asset,
            @RequestParam(defaultValue = "") String search, @RequestParam(defaultValue = "1") int page) throws IOException {
        return service.listingPage(id, asset, search, page);
    }
    @DeleteMapping("/listings/preview/{id}") @ResponseStatus(HttpStatus.NO_CONTENT)
    public void removeListingPreview(@PathVariable String id) throws IOException { service.removeListingPreview(id); }
    @PostMapping("/runs/{id}/cancel") public ObjectNode cancel(@PathVariable String id) { return service.cancel(id); }
    /** A new run of the same source and scope, from the first stage. Saved corrections are rerun from QA Review instead. */
    @PostMapping("/runs/{id}/restart") @ResponseStatus(HttpStatus.ACCEPTED)
    public ObjectNode restart(@PathVariable String id) throws IOException { return service.replay(id, null, 0); }
    /** Continue a stopped run in place from the stage where it stopped. */
    @PostMapping("/runs/{id}/resume") @ResponseStatus(HttpStatus.ACCEPTED)
    public ObjectNode resume(@PathVariable String id) throws IOException { return service.resume(id); }
    /** Send a file whose SOT validation passed to its asset type's Pending folder, and notify the admins. */
    @PostMapping("/runs/{id}/pending") public ObjectNode sendToPending(@PathVariable String id) throws IOException { return service.sendToPending(id); }
    @PostMapping("/runs/{id}/final-dataset") public ObjectNode sendToFinalDataset(@PathVariable String id) throws IOException { return service.sendToFinalDataset(id); }
    @GetMapping("/reports") public List<ObjectNode> reports() throws IOException { return service.reports(); }
    @GetMapping("/reports/{id}/preview") public ObjectNode preview(@PathVariable String id, @RequestParam(defaultValue = "0") int page, @RequestParam(defaultValue = "false") boolean ignored) throws IOException { return ignored ? service.preview(id, page, true) : service.preview(id, page); }
    @PutMapping("/reports/{id}/findings/{row}/ignore") public ObjectNode ignore(@PathVariable String id, @PathVariable int row, @RequestBody com.fasterxml.jackson.databind.JsonNode request) throws IOException { return service.ignoreFinding(id, row, request); }
    @GetMapping("/reports/{id}/affected-ids") public ObjectNode affectedIds(@PathVariable String id,
            @RequestParam int row, @RequestParam(defaultValue = "0") int page, @RequestParam(defaultValue = "") String search) throws IOException {
        return search.isEmpty() ? service.affectedIds(id, row, page) : service.affectedIds(id, row, page, search);
    }
    @GetMapping("/reports/{id}/download") public ResponseEntity<FileSystemResource> download(@PathVariable String id,
            @RequestParam(defaultValue = "csv") String format) throws IOException {
        if (!List.of("csv", "spreadsheet", "json").contains(format)) throw new org.springframework.web.server.ResponseStatusException(HttpStatus.BAD_REQUEST, "Unknown report format.");
        Path path = format.equals("json") ? service.jsonReportPath(id) : service.reportPath(id);
        String name = service.reportName(id);
        if (format.equals("json")) name = name.replaceFirst("(?i)\\.csv$", ".json");
        return ResponseEntity.ok().contentType(MediaType.parseMediaType(format.equals("json") ? "application/json; charset=utf-8" : "text/csv; charset=utf-8"))
                .header(HttpHeaders.CONTENT_DISPOSITION, ContentDisposition.attachment().filename(name, StandardCharsets.UTF_8).build().toString())
                .header("X-Content-Type-Options", "nosniff").body(new FileSystemResource(path));
    }
}

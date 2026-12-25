package com.barkr.portal;

import com.fasterxml.jackson.databind.node.ObjectNode;
import org.springframework.web.bind.annotation.*;
import java.io.IOException;

@RestController
@RequestMapping("/api/activity")
public class ActivityController {
    private final ActivityLog log;
    public ActivityController(ActivityLog log) { this.log = log; }
    @GetMapping public ObjectNode list(@RequestParam(defaultValue = "") String user, @RequestParam(defaultValue = "") String action,
            @RequestParam(defaultValue = "") String runId, @RequestParam(defaultValue = "") String from,
            @RequestParam(defaultValue = "") String to, @RequestParam(defaultValue = "1") int page,
            @RequestParam(defaultValue = "25") int pageSize) throws IOException {
        return log.query(user, action, runId, from, to, page, pageSize);
    }
}

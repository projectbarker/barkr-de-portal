---
name: asana-board
description: Keep the team's Asana board (project "Full-Stack Development") in step with the work. Use whenever work in this repo starts, is pushed, is released to staging or production, is finished, waits on someone or gets blocked, and when asked to "update Asana", "update the board", "add a task", "log this in Asana", "move it to done" or "what's on the sprint". The same skill sits in every Barkr repo.
---

# Asana board: every piece of work shows where it stands

The team plans and reports its work on one Asana board: workspace thebarkerprice.com, project **Full-Stack Development** (`1211413897802625`). Anyone who opens it should see what is being worked on, what shipped where, and what is waiting on whom, without having to ask.

Use the Asana connector (`mcp__claude_ai_Asana__*`; load the tools with ToolSearch first). If it isn't connected, say so in your reply and list the changes to make by hand. Never skip the update without saying so.

## When to update

Update the board in the same turn as the work, once the work has happened (not as a plan). Then say in one line of your reply what changed on the board.

| What happened | On the board |
|---|---|
| Work starts on something new | Search first. If there's no task, create one in In Progress with Status In Progress. If its task is in Tasks, move it to In Progress. |
| Pushed to `development`, released to staging, or a PR opened | Rewrite the status line in the notes (what is where, the commit or PR). The lane stays the same. |
| Waits on a person: a design OK, a review, a test, a go-ahead to merge | Move it to For Review with Status Needs Review. The italic line says who it waits on and for what. |
| Can't go on: a secret, access, another team, a decision outside the team | Move it to On Hold with Status Blocked. The italic line says what would unblock it. |
| Done: shipped where the task said (see below) | Set Status Complete and `completed: true`, and move it to the current SPRINT section. |
| A bug or follow-up found that won't be done now | Create a new task in Tasks with Status Not Started. |
| Several small fixes under one umbrella task (e.g. "Fix the Portal Refresh Bugs…") | Add one dated comment to the umbrella task per batch, with a bullet per fix. |

**Done means shipped where the task asks.**
- Portal Refresh, MIX and website work counts as done on staging, unless the task names production.
- A task that names production is done once it is live there and the person has checked it. Until they have, it stays in For Review.
- Never mark a task Complete just because the code is written.

**Make one task per piece of work someone would look for** (a feature, a fix with its own story, a release), not one per commit.

## Board layout

Open work sits in lane sections; finished work moves to a sprint section.

| Section | GID | Holds |
|---|---|---|
| Tasks | `1213274953276251` | Not started |
| In Progress | `1213274953276252` | Being worked on |
| On Hold | `1213274953276253` | Blocked, or waiting on an approval from outside the team |
| Revisions, For QA | `1213794688172260`, `1213274953276254` | The QA team's lanes |
| For Review | `1213274953276255` | Waiting on someone's check |
| SPRINT (start - end) | new each sprint | Only the work finished in that sprint |

**Sprints:**
- A sprint runs two weeks, from a Monday to the Friday of the following week, e.g. "SPRINT (December 28 - January 8)".
- To find the current sprint, call `get_project` with `include_sections: true` and pick the SPRINT section whose dates include today.
- The connector can't add sections. If the current sprint has no section yet, ask the person to add it, and leave the finished task completed in its lane until then.

**Moving a task:** call `update_tasks` with `add_projects: [{ project_id: "1211413897802625", section_id }]` to move it to that section. Setting Status doesn't move the task, so do both.

## Fields

| Field | GID | Options |
|---|---|---|
| Status | `1211413897847618` | Not Started `1211413897847619`, In Progress `1211413897847620`, Needs Review `1211851434342639`, Blocked `1211413897847621`, Complete `1211851434342638`, Backlogged `1211851434342640` |
| Priority | `1211413897847613` | High `1211413897847614`, Medium `1211413897847615`, Low `1211413897847616` |
| Effort | `1211413897802647` | Small `1211413897802648`, Medium `1211413897802649`, Large `1211413897802650` |

Pass the option GIDs, e.g. `custom_fields: { "1211413897847618": "1211851434342638" }`. `create_tasks` takes the same map as a JSON string.

Every new task gets:
- Status, Priority and Effort;
- an assignee (`"me"` for your own work);
- `start_on`;
- `due_on`: the sprint's last day, unless agreed otherwise.

## Writing a task

**Title:** a product tag, then a plain-English verb phrase in Title Case, e.g. `[Portal] Upload Several Signed Files to a Legacy Contract`. Tag by product, not by repo:

| Repo | Tag |
|---|---|
| barkr-portal, barkr-parsing-backend, barkr-pricing-backend | `[Portal]` (but `[Mix]` for work on MIX's copy of the parsing backend) |
| barkr-mix, barkr-mix-backend, barkr-snapshot-scraper, snapshot-scraping-architecture | `[Mix]` |
| barkr-web, barkr-wordpress | `[Website]` |
| barkr-de-portal | `[DE Portal]` |
| No code: meetings, reviews, planning | `[Team]` |

**Notes** (`html_notes`), in this order:
1. A short paragraph on what and why, written for someone who doesn't read the code.
2. Bullets, each with a bold lead-in: what changed, where it is, links to commits or PRs, Figma frames.
3. One italic last line: where it stands, or what it waits on.

The notes always say what is true now: rewrite them as the work moves, and keep the history in comments.

**HTML in notes:**
- Allowed elements: `<body>` as the root, `<strong> <em> <u> <s> <code> <ol> <ul> <li> <a> <blockquote> <pre> <h1> <h2> <hr/>`, and tables as `<table><tr><td>`.
- Only `<a>` may carry attributes.
- To link a task, write `<a data-asana-gid="…"/>`.

## Before you change anything

- **Search first** (`search_tasks` with `projects_any: "1211413897802625"`, a few words of the title, completed tasks included) so you never create a duplicate. A subtask has no section of its own; update it where it is.
- **Change only what your work touched.** Other people's tasks, dates and lanes are theirs. If one looks wrong, say so in your reply instead.
- **Nothing sensitive:** no secrets, tokens, passwords, emails or personal data. Name a client company only when the task can't be understood without it.
- If the person says to leave the board alone this time, leave it.

This file is the same in every Barkr repo (barkr-portal, barkr-web, barkr-wordpress, barkr-parsing-backend, barkr-pricing-backend, barkr-mix, barkr-mix-backend, barkr-snapshot-scraper, snapshot-scraping-architecture, barkr-de-portal). When you change it, change every copy.

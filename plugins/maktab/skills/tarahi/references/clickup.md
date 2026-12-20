# ClickUp

Tools come from ClickUp's MCP server (`https://mcp.clickup.com/mcp`). A
project is a task; its shaping doc is a ClickUp Doc with one page per version.
Before any read, search the repo's `AGENTS.md`, `CLAUDE.md` and docs for
ClickUp rules: the issues list, the project relationship field, statuses,
where Docs live. Those ids come from there or from the user; never assume
another repo's.

## Read

| Need | Tool |
|---|---|
| Project task | `clickup_get_task` with the id from its URL, not the custom id (`DEV-123`) |
| Issues | `clickup_filter_tasks` below |
| The shaping Doc | `<Project> — Shaping`, or the Doc an announcement links: from the task's comments, else `clickup_search` below, else ask |
| Versions | `clickup_list_document_pages`, then `clickup_get_document_pages` |
| Review threads | `clickup_get_task_comments` on the project task, then `clickup_get_threaded_comments` |

Doc search: `keywords` the project name, `filters: {asset_types: ["doc"]}`;
a title match isn't guaranteed.

Issues: `clickup_filter_tasks` with `list_ids` the issues list,
`include_closed: true`, and
`custom_fields: [{"field_id": "<field id>", "operator": "ANY", "value": "[\"<project task id>\"]"}]`.
A relationship field refuses `=`; its value is a JSON-array string.

A version is a page titled `Shaping vN`; an unnumbered `Shaping` page is v1.
Other pages in the Doc (research, meeting notes) are sources, not versions.
A shaping Doc with no version page holds no shaping yet: draft v1 into it.
Any other Doc the task links is a source, never a publish target.

Review happens in comments on the project task: the MCP can't read comments
on Doc pages. A revision answers the threads posted since vN-1's announcement
comment, and the replies under that comment; with none, ask the user which
threads review vN-1. If reviewers commented on the Doc itself, ask the user
for them.

## Publish

- **The Doc:** the project's existing shaping Doc. With none, create it with
  `clickup_create_document`: `name` `<Project> — Shaping`, `parent` the
  project task's list (`type: "6"`) unless the repo's docs name another,
  `visibility` from the repo's docs, else ask, `create_page` `false`. The
  new Doc shares the publish yes. Every publish yes names the target Doc;
  for a new one, its parent and visibility too.
- **The version:** a new page, always, with `clickup_create_document_page`:
  `name` `Shaping vN` (the highest existing version plus one),
  `content_format` `text/md`. Never update an earlier page.
- **Links** (Supersedes, the announcement, issues): use the URL a tool
  returns, else the Doc's URL and the page name (`Shaping vN`). Never build
  a page URL.
- **Supersedes** in the header links the previous version's page.
- Keep markdown plain: simple tables, images as links.

## After publishing (each on its own yes)

- **Announce:** the project task links its Doc only through comments, so
  offer this for v1 too. One `clickup_create_comment` on the project task:
  the vN link and, on a revision, a line on what changed (Appendix A). Mention
  the owner when the doc names one, as `[@Name](#user_mention#<user id>)`.
  User ids for mentions and assignees come from the repo's docs or the user;
  without one, leave the mention or assignee out.
  Never resolve or delete comments.
- **ADR links:** `clickup_update_document_page` on the page just published.
  With no Appendix B, `content_edit_mode` `append` with `## Appendix B` and
  the links, after a leading blank line. Otherwise, `replace` resends the
  whole page: add the links to Appendix B in the local draft and send it all.
  Never touch another page.
- **Issues:** one `clickup_create_task` per picked issue, in the repo's
  issues list: `name` from the `Missing:` item or Open decision, the doc
  linked in the description, the repo's initial status if it names one, and
  an assignee only when the doc names an owner. Never pass `parent`. A
  repeated call creates a duplicate, so on an error check the list before
  retrying.
- **The project link** on each issue: its relationship field set to the
  project task,
  `custom_fields: [{"id": "<field id>", "value": "{\"add\":[\"<project task id>\"]}"}]`
  (the value is a JSON string). Without the ids in the repo's docs, read them
  with `clickup_get_custom_fields` on the list and confirm them with the user.

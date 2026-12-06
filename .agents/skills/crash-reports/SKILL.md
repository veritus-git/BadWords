---
name: crash-reports
description: >-
  BadWords crash report workflow for `raport/open/` and `raport/resolved/`: inspecting open
  reports, resolving them (report.json + move), and writing the mandatory Polish error section
  for the Product Owner. Load on every code change, feature, or bugfix task (unless PO opted out).
---

# Crash Reports Workflow (`raport/`)

1. **Inspect (mandatory unless PO opts out):** at the start of / during every code change, list and read `raport/open/`. Never edit or reprocess `raport/resolved/` unless explicitly asked. If `raport/open/` is missing or unmounted, report the gap explicitly - never assume zero reports.
2. **Resolve:** when you fix a crash from `raport/open/`, update its `report.json`: `"status": "resolved"`, `"resolved_at"` (RFC3339), `"resolved_by": "Agent AI"`, `"fix_note"` (root cause, changed files, tests). Then move the whole folder `raport/open/<folder>` to `raport/resolved/<folder>`.
3. **Polish report section (final reply, unless told otherwise):** a dedicated section explaining EVERY report still open: what the user clicks/sees on screen, why and where it crashes, how to fix it; plus which ones were fixed and moved in this session.
4. **Opt-out:** if the PO opts out for the session (e.g. docs-only), do not move or edit anything, but still list the open reports briefly in Polish.
5. **PO Notes & AI Triage (`raport/notes/`):** inspect open threads (`raport/notes/*/triage.md` + `note.json` where `"status": "open"`) alongside `raport/open/` to catch PO bug reports, ideas, and screenshots already pre-triaged by the RPi5 read-only workers. Inspect attached images when relevant; mark `"status": "done"` in `note.json` only after the PO confirms or the request is implemented.
6. `raport/` is gitignored - never commit it.

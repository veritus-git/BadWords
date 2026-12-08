---
name: implementation-planning
description: >-
  Two-tier BadWords developer workflow for PO feature/bug requests: read-only audit first,
  in-chat implementation for small tasks (<= main agent + 2 subagents), or temporary Polish
  prompt plans in docs/ with clickable GitHub ToC and final verification prompt for large
  multi-session work, followed by cleanup and English archiving in docs/archive/IMPLEMENTATIONS.md.
---

# Implementation Planning & Verification Workflow

Load this skill whenever the Product Owner (PO) describes a new feature, refactor, or multi-part task.

## 1. Mandatory Audit-First Phase (Always)

1. Inspect relevant code, docs, `docs/DEV_STATE.md`, `raport/open/`, and `raport/notes/` strictly **read-only**. Never modify files during discovery.
2. Identify root causes, architectural zone constraints (Red/Yellow/Green), affected modules, and real dependencies.
3. Present a concrete plan in **plain Polish** (ASCII `-` only, real user scenarios, zero raw code unless asked) together with numbered clarifying questions/decisions.
4. Wait for PO confirmation before implementing.

## 2. Choose Execution Tier (Strict Threshold)

- **Tier 1 - Small / Medium Task (main agent alone OR main agent + max 2 subagents, fits cleanly in one chat):**
  - Do **NOT** create a temporary prompt file in `docs/`.
  - After PO confirms the plan, implement directly in the current chat, verify thoroughly, and finish with `session-closeout`.
- **Tier 2 - Large / Complex Multi-Session Work (exceeds main agent + 2 subagents, or risks context bloat):**
  - Generate ONE temporary working plan file in **Polish** inside `docs/`, e.g. `docs/PLAN_<SHORT_SLUG>.md`.
  - Keep it fully compatible with **GitHub-Flavored Markdown** because the PO reads and navigates it on GitHub.

## 3. Required Structure of Temporary Polish Plan Files (`docs/PLAN_*.md`)

1. **Clickable Table of Contents at the very top** (`## Spis tresci`), linking directly to every session prompt heading and to the Final Verification Prompt so the PO never has to scroll manually through long documents:
   - Verify every `#anchor` matches GitHub's exact heading slug rule (lowercase, spaces -> `-`, punctuation removed, keep Polish letters as rendered by GitHub, ASCII `-` only - never `\u2014` or `\u2013`).
   - Prefer clean ASCII-safe or consistent heading text so anchors are 100% deterministic.
2. **Confirmed PO Decisions (`## Zatwierdzone decyzje PO`)** and **Progress Checklist (`- [ ]` / `- [x]`)**.
3. **Self-Contained Copy-Paste Prompts** (one section per fresh implementation chat):
   - Context & exact goal in plain language.
   - Mandatory read-only files/zones to check first (including `# INVARIANT:` guards and Red/Yellow zone limits).
   - Concrete acceptance criteria, required tests, visual PNG checks (`ui-visual-qa`), VM checks (`vm-verification`), and note/crash-report closures.
   - Explicit closeout reminder (`session-closeout`: update `docs/DEV_STATE.md`, tick `[x]` in the plan file, sync `BadWords FILES`, commit, `git push all`).
4. **Mandatory Final Verification Prompt (`## Prompt koncowy - weryfikacja w pierwszym czacie`)** at the end:
   - Designed to be pasted back into the **original planning chat** after all implementation sessions finish.

## 4. Final Verification, Auto-Fix, Cleanup & Archiving

When the PO pastes the Final Verification Prompt back into the initial chat:

1. Audit every implemented session against the confirmed plan, live codebase, full test suite (`python3 run_tests.py`, `cargo test`), visual PNGs (`read_file`), and open notes/crash reports.
2. **Small / obvious bugs or gaps:** fix them directly yourself, re-run verification, and explain to the PO in clear Polish exactly what was wrong and how you fixed it.
3. **Major deviations or product trade-offs:** stop and ask the PO numbered decisions before changing product behavior.
4. **Cleanup & Permanent English Archive:**
   - Append a concise, structured **English** entry to `docs/archive/IMPLEMENTATIONS.md` (date, title, scope, key PO decisions, affected areas, verification summary).
   - Delete the temporary Polish `docs/PLAN_*.md` file so `docs/` stays clean.
   - Update `docs/DEV_STATE.md` and complete `session-closeout`.

## 5. Language Separation Invariant

- Temporary PO working plans/prompts (`docs/PLAN_*.md`): **Polish** (deleted upon completion).
- Permanent repository files (`docs/archive/IMPLEMENTATIONS.md`, `docs/DEV_STATE.md`, `docs/CEMENTED.md`, code, comments, commits): **English**.
